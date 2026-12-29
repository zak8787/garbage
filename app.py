"""校園垃圾分類 AI 影像辨識系統

執行：python app.py          只有這台電腦可以使用
      python app.py --lan    同一個 Wi-Fi 的手機也可以開啟（管理頁仍只限本機）
"""
import argparse
import base64
import csv
import io
import json
import socket
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from urllib.parse import urlsplit

import cv2
from flask import Flask, abort, jsonify, render_template, request, send_from_directory

import vision

BASE = vision.BASE
DATA = BASE / "data"
PHOTOS = DATA / "photos"
DB = DATA / "records.db"
CFG = vision.load_json("config.json")
RULES = vision.load_json("rules.json")
STATUS = {"pending": "待確認", "confirmed": "使用者已確認", "corrected": "管理者已修正", "verified": "管理者已確認"}

app = Flask(__name__)
app.json.ensure_ascii = False
app.config["MAX_CONTENT_LENGTH"] = CFG["max_upload_mb"] * 1024 * 1024
model = vision.Classifier()


def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    PHOTOS.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS records(
            id TEXT PRIMARY KEY, created TEXT NOT NULL, predicted TEXT NOT NULL,
            confidence REAL NOT NULL, scores TEXT NOT NULL, status TEXT NOT NULL,
            final TEXT, updated TEXT)""")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def data_url(img, side=360):
    ok, buf = cv2.imencode(".png", vision.shrink(img, side))
    return "data:image/png;base64," + base64.b64encode(buf).decode()


def is_local():
    return request.remote_addr in ("127.0.0.1", "::1")


def admin_only():
    if not is_local():
        abort(403, "紀錄與修正功能只開放給執行系統的這台電腦。")


@app.before_request
def same_site_only():
    """擋下其他網站冒用瀏覽器送來的寫入要求。"""
    origin = request.headers.get("Origin")
    if request.method == "POST" and origin and urlsplit(origin).netloc != request.host:
        abort(403, "不接受來自其他網站的要求。")


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def show_error(e):
    text = f"檔案超過 {CFG['max_upload_mb']} MB，請換一張較小的圖片。" if e.code == 413 else e.description
    if e.code == 404 and not request.path.startswith("/api/"):
        text = "找不到這個頁面。"
    return jsonify(error=text), e.code


def read_photo():
    f = request.files.get("photo")
    if not f or not f.filename:
        raise vision.PhotoError("沒有收到圖片，請先選擇或拍攝照片。")
    return vision.decode(f.read())


@app.errorhandler(vision.PhotoError)
def photo_error(e):
    return jsonify(error=str(e), retake=True), 422


def number(name, low, high):
    raw = request.form.get(name, "")
    if raw == "":
        return None
    try:
        return min(high, max(low, int(raw)))
    except ValueError:
        abort(400, f"參數 {name} 必須是整數。")


@app.get("/")
def index():
    return render_template("index.html", rules=RULES, threshold=CFG["confidence_threshold"], admin=is_local())


@app.get("/samples/<path:name>")
def sample(name):
    return send_from_directory(BASE / "samples", name)


@app.get("/api/samples")
def samples():
    return jsonify(sorted(p.name for p in (BASE / "samples").glob("*.jpg")))


@app.post("/api/recognize")
def recognize():
    img = read_photo()
    quality = vision.check_quality(img, CFG)
    if quality["problem"]:
        raise vision.PhotoError(quality["problem"])

    # 預設用整張照片推論；使用者有框選時只看框內（座標為千分比）。
    # 驗證集比較過：複雜背景下自動定位的裁切反而較不準，所以不自動套用。
    box = [number(k, 0, 1000) for k in ("x", "y", "w", "h")]
    if None in box or box[2] < 10 or box[3] < 10:
        box = None
        scores = model.predict(img)
    else:
        ih, iw = img.shape[:2]
        scores = model.predict(vision.crop(img, [box[0] * iw // 1000, box[1] * ih // 1000,
                                                 box[2] * iw // 1000, box[3] * ih // 1000]))

    k = int(scores.argmax())
    label, conf = vision.CLASSES[k], float(scores[k])
    low = conf < CFG["confidence_threshold"] or label == "other"
    rid = uuid.uuid4().hex
    cv2.imencode(".jpg", vision.shrink(img, 640))[1].tofile(str(PHOTOS / f"{rid}.jpg"))
    score_map = {c: round(float(s), 4) for c, s in zip(vision.CLASSES, scores)}
    with closing(connect()) as db, db:
        db.execute("INSERT INTO records VALUES(?,?,?,?,?,?,?,?)",
                   (rid, now(), label, conf, json.dumps(score_map), "pending", None, None))
    return jsonify(id=rid, label=label, confidence=conf, scores=score_map, needs_review=low,
                   rule=RULES[label], quality=quality, boxed=box is not None)


@app.post("/api/process")
def process():
    """影像處理過程：可調整 T 與面積下限，不寫入紀錄。"""
    img = read_photo()
    r = vision.locate(img, number("threshold", 0, 254), number("min_area", 1, 50000) or 500)
    stages = {k: data_url(v) for k, v in r.pop("stages").items()}
    box = r.pop("box")
    if box:
        ih, iw = img.shape[:2]
        box = [box[0] / iw, box[1] / ih, box[2] / iw, box[3] / ih]
    return jsonify(**r, box=box, stages=stages)


@app.post("/api/records/<rid>/feedback")
def feedback(rid):
    """使用者確認：正確就結案，不正確則留給管理者。"""
    ok = (request.get_json(silent=True) or {}).get("correct")
    if not isinstance(ok, bool):
        abort(400, "請指定結果是否正確。")
    with closing(connect()) as db, db:
        row = db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
        if not row:
            abort(404, "找不到這筆紀錄。")
        if row["status"] in ("corrected", "verified"):
            abort(400, "管理者已處理這筆紀錄。")
        db.execute("UPDATE records SET status=?, final=?, updated=? WHERE id=?",
                   ("confirmed" if ok else "pending", row["predicted"] if ok else None, now(), rid))
    return jsonify(ok=True)


@app.post("/api/records/<rid>/correct")
def correct(rid):
    admin_only()
    label = (request.get_json(silent=True) or {}).get("label")
    if label not in RULES:
        abort(400, "類別不正確。")
    with closing(connect()) as db, db:
        row = db.execute("SELECT predicted FROM records WHERE id=?", (rid,)).fetchone()
        if not row:
            abort(404, "找不到這筆紀錄。")
        db.execute("UPDATE records SET status=?, final=?, updated=? WHERE id=?",
                   ("verified" if label == row["predicted"] else "corrected", label, now(), rid))
    return jsonify(ok=True)


@app.post("/api/records/<rid>/delete")
def delete(rid):
    admin_only()
    with closing(connect()) as db, db:
        if not db.execute("DELETE FROM records WHERE id=?", (rid,)).rowcount:
            abort(404, "找不到這筆紀錄。")
    (PHOTOS / f"{rid}.jpg").unlink(missing_ok=True)
    return jsonify(ok=True)


def query():
    where, args = [], []
    if request.args.get("label") in RULES:
        where.append("COALESCE(final, predicted)=?")
        args.append(request.args["label"])
    if request.args.get("status") in STATUS:
        where.append("status=?")
        args.append(request.args["status"])
    sql = "SELECT * FROM records" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY created DESC, rowid DESC"
    with closing(connect()) as db:
        return [dict(r) for r in db.execute(sql, args)]


@app.get("/api/records")
def records():
    admin_only()
    rows = query()
    with closing(connect()) as db:
        total, pending, checked, right = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(status='pending'),0), COALESCE(SUM(final IS NOT NULL),0),"
            " COALESCE(SUM(final=predicted),0) FROM records").fetchone()
    return jsonify(records=[{**r, "scores": json.loads(r["scores"]), "status_name": STATUS[r["status"]]} for r in rows[:200]],
                   matched=len(rows), total=total, pending=pending, checked=checked, right=right)


@app.get("/api/records.csv")
def records_csv():
    admin_only()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["編號", "時間", "AI 辨識", "信心值", "狀態", "最後類別", "更新時間"])
    for r in query():
        w.writerow([r["id"], r["created"], RULES[r["predicted"]]["name"], f"{r['confidence']:.3f}",
                    STATUS[r["status"]], RULES[r["final"]]["name"] if r["final"] else "", r["updated"] or ""])
    # 加上 BOM，Excel 才能正確顯示中文
    return app.response_class("\ufeff" + out.getvalue(), mimetype="text/csv",
                              headers={"Content-Disposition": "attachment; filename=records.csv"})


@app.get("/photos/<rid>.jpg")
def photo(rid):
    admin_only()
    return send_from_directory(PHOTOS, f"{rid}.jpg")


init_db()

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--lan", action="store_true", help="允許同一網路的裝置連線")
    ap.add_argument("--port", type=int, default=5000)
    a = ap.parse_args()
    print(f"\n系統已啟動，請用瀏覽器開啟 http://127.0.0.1:{a.port}")
    if a.lan:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 9))         # 不會送出資料，只用來取得本機區網位址
                print(f"手機請連同一個 Wi-Fi，開啟 http://{s.getsockname()[0]}:{a.port}")
        except OSError:
            print("找不到區網位址，請確認已連上 Wi-Fi。")
    print("要結束系統，請按 Ctrl+C。\n")
    app.run(host="0.0.0.0" if a.lan else "127.0.0.1", port=a.port, threaded=True)
