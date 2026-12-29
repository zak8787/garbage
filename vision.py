"""影像處理：品質檢查、物件定位、分類模型推論。

物件定位使用課堂第 11～13 週的方法：
  灰階 → 3×3 中值濾波 → 二值化（亮度 > T）→ 侵蝕、膨脹 → 連通區域 → 面積下限 → 裁切
"""
import os

os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(60_000_000))

import json
import threading
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent
CLASSES = ["bottle", "can", "cup", "other"]
WORK_SIDE = 480            # 定位與品質檢查時使用的長邊（像素）


class PhotoError(Exception):
    """照片不能用；訊息會直接顯示給使用者。"""


def decode(data: bytes):
    """只接受 JPG / PNG，依檔案內容判斷，不看副檔名。"""
    if not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
        raise PhotoError("檔案不是 JPG 或 PNG 圖片，請重新選擇。")
    try:
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error:
        img = None
    if img is None:
        raise PhotoError("圖片損毀或尺寸過大，無法讀取，請重新拍攝或上傳。")
    if min(img.shape[:2]) < 64:
        raise PhotoError("圖片太小（短邊不到 64 像素），請重新拍攝。")
    return shrink(img, 1280)


def shrink(img, side):
    f = side / max(img.shape[:2])
    if f >= 1:
        return img
    return cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)


def check_quality(img, cfg):
    """用平均亮度與拉普拉斯變異數判斷過暗、過亮或模糊。"""
    gray = cv2.cvtColor(shrink(img, WORK_SIDE), cv2.COLOR_BGR2GRAY)
    brightness = float(gray.mean())
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    problem = None
    if brightness < cfg["min_brightness"]:
        problem = "照片太暗，請到明亮的地方重新拍攝。"
    elif brightness > cfg["max_brightness"]:
        problem = "照片過亮，請避開強光重新拍攝。"
    elif sharpness < cfg["min_sharpness"]:
        problem = "照片太模糊，請拿穩並對焦後重新拍攝。"
    return {"brightness": round(brightness, 1), "sharpness": round(sharpness, 1), "problem": problem}


def locate(img, threshold=None, min_area=500):
    """找出主要物件。threshold=None 時以 Otsu 自動決定 T。"""
    small = shrink(img, WORK_SIDE)
    scale = img.shape[1] / small.shape[1]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    median = cv2.medianBlur(gray, 3)
    if threshold is None:
        t, mask = cv2.threshold(median, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        t, mask = cv2.threshold(median, threshold, 255, cv2.THRESH_BINARY)
    # 影像邊框多半是背景；若邊框大多是白色，代表物件比背景暗，需要反相
    border = np.concatenate([mask[0], mask[-1], mask[:, 0], mask[:, -1]])
    inverted = bool(border.mean() > 127)
    if inverted:
        mask = cv2.bitwise_not(mask)
    kernel = np.ones((3, 3), np.uint8)
    clean = cv2.dilate(cv2.erode(mask, kernel), kernel)

    n, labels, stats, centers = cv2.connectedComponentsWithStats(clean, connectivity=8)
    h, w = gray.shape
    kept = [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= min_area]
    # 主要物件：面積大、靠近畫面中央者優先
    def score(i):
        dx, dy = centers[i][0] / w - .5, centers[i][1] / h - .5
        return stats[i, cv2.CC_STAT_AREA] * (1 - min(1, 1.4 * np.hypot(dx, dy)))
    best = max(kept, key=score) if kept else None
    box = None
    if best is not None:
        x, y, bw, bh = (int(v) for v in stats[best, :4])
        if 0.02 < bw * bh / (w * h) < 0.95:
            pad = .12 * max(bw, bh)
            x0, y0 = max(0, x - pad), max(0, y - pad)
            x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
            box = [int(v * scale) for v in (x0, y0, x1 - x0, y1 - y0)]

    marked = np.full((h, w, 3), (38, 44, 52), np.uint8)
    for i in range(1, n):
        marked[labels == i] = (92, 158, 214) if i in kept else (90, 90, 96)
    if best is not None:
        marked[labels == best] = (74, 106, 196)
    return {
        "threshold": int(t), "inverted": inverted, "min_area": min_area,
        "regions": n - 1, "kept": len(kept), "box": box,
        "main_area": int(stats[best, cv2.CC_STAT_AREA]) if best is not None else 0,
        "stages": {"gray": gray, "median": median, "mask": mask, "clean": clean, "regions": marked},
    }


def crop(img, box):
    x, y, w, h = box
    x, y = max(0, x), max(0, y)
    part = img[y:y + h, x:x + w]
    return part if min(part.shape[:2] or (0,)) >= 16 else img


def letterbox(img, side=224):
    """等比例縮放並補灰邊成正方形，避免物件變形。"""
    h, w = img.shape[:2]
    f = side / max(h, w)
    small = cv2.resize(img, (max(1, round(w * f)), max(1, round(h * f))), interpolation=cv2.INTER_AREA)
    out = np.full((side, side, 3), 114, np.uint8)
    y, x = (side - small.shape[0]) // 2, (side - small.shape[1]) // 2
    out[y:y + small.shape[0], x:x + small.shape[1]] = small
    return out


class Classifier:
    def __init__(self, path=BASE / "model" / "trash_mobilenetv2.onnx"):
        # 以位元組載入，資料夾名稱含中文時也能讀
        self.net = cv2.dnn.readNetFromONNX(np.frombuffer(Path(path).read_bytes(), np.uint8))
        self.lock = threading.Lock()

    def predict(self, img):
        rgb = letterbox(img)[:, :, ::-1].astype(np.float32)
        blob = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None])
        with self.lock:
            self.net.setInput(blob)
            p = self.net.forward().reshape(-1)
        return p.astype(float)


def load_json(name):
    return json.loads((BASE / name).read_text(encoding="utf-8"))
