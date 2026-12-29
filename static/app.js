const $ = id => document.getElementById(id);
let photo = null, picked = null, stream = null, current = null;

function toast(text) {
  $("toast").textContent = text; $("toast").hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => $("toast").hidden = true, 5000);
}
// 小工具：建立元素，文字一律以 textContent 寫入
function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.filter(k => k != null)); return e;
}
async function api(url, options) {
  let r;
  try { r = await fetch(url, options); } catch { throw new Error("連不到系統，請確認程式還在執行。"); }
  const j = await r.json().catch(() => ({ error: "系統發生錯誤，請看終端機的訊息。" }));
  if (!r.ok) throw Object.assign(new Error(j.error || "系統發生錯誤，請再試一次。"), { retake: j.retake });
  return j;
}
const post = (url, data) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

/* ---------- 分頁 ---------- */
document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("on", x === b));
  document.querySelectorAll("main").forEach(m => m.hidden = m.id !== b.dataset.tab);
  if (b.dataset.tab !== "use") stopCamera();
  if (b.dataset.tab === "steps") runSteps();
  if (b.dataset.tab === "admin") loadRecords();
});

/* ---------- 輸入照片 ---------- */
function setPhoto(blob) {
  stopCamera();
  photo = blob; picked = null; $("box").hidden = true;
  URL.revokeObjectURL($("preview").src);
  $("preview").src = URL.createObjectURL(blob);
  $("empty").hidden = true; $("stage").hidden = false; $("hint").hidden = false; $("go").disabled = false;
  $("result").replaceChildren(el("p", { className: "note", textContent: "按「開始辨識」取得結果。" }));
}
function resetPhoto() {
  photo = null; $("stage").hidden = true; $("hint").hidden = true; $("empty").hidden = false; $("go").disabled = true;
}
$("preview").onerror = () => { if (photo) { resetPhoto(); showProblem("這個檔案無法顯示，請選擇 JPG 或 PNG 圖片。"); } };
$("file").onchange = e => { if (e.target.files[0]) setPhoto(e.target.files[0]); e.target.value = ""; };
const drop = $("drop");
drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) setPhoto(e.dataTransfer.files[0]); };

function stopCamera() {
  if (stream) stream.getTracks().forEach(t => t.stop());
  stream = null; $("video").hidden = true; $("cam").textContent = "開啟鏡頭";
  if (photo) $("stage").hidden = false; else $("empty").hidden = false;
}
$("cam").onclick = async () => {
  if (stream) {
    const v = $("video"), c = el("canvas", { width: v.videoWidth, height: v.videoHeight });
    if (!v.videoWidth) return;
    c.getContext("2d").drawImage(v, 0, 0);
    return c.toBlob(setPhoto, "image/jpeg", .92);
  }
  if (!navigator.mediaDevices) return toast("這個網址不能直接開鏡頭。手機請按「選擇或拍攝照片」。");
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1280 } } });
    $("video").srcObject = stream; await $("video").play();
    $("video").hidden = false; $("stage").hidden = true; $("empty").hidden = true; $("cam").textContent = "拍下這張";
  } catch { stopCamera(); toast("無法使用鏡頭，請檢查瀏覽器的鏡頭權限。"); }
};
api("/api/samples").then(names => {
  if (!names.length) return;
  $("samples").append(...names.map((n, i) => el("button", { title: "範例照片", ariaLabel: `使用範例照片 ${i + 1}`,
    onclick: async () => setPhoto(await (await fetch("/samples/" + n)).blob()) }, el("img", { src: "/samples/" + n, alt: "" }))));
}).catch(() => {});

/* ---------- 在照片上框選 ---------- */
let start = null;
const at = e => { const r = $("preview").getBoundingClientRect();
  return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))]; };
function drawBox(b) {
  $("box").hidden = !b;
  if (b) ["left", "top", "width", "height"].forEach((k, i) => $("box").style[k] = b[i] * 100 + "%");
}
$("stage").onpointerdown = e => { e.preventDefault(); start = at(e); $("stage").setPointerCapture(e.pointerId); };
$("stage").onpointermove = e => { if (!start) return; const p = at(e);
  picked = [Math.min(p[0], start[0]), Math.min(p[1], start[1]), Math.abs(p[0] - start[0]), Math.abs(p[1] - start[1])]; drawBox(picked); };
$("stage").onpointerup = $("stage").onpointercancel = () => { start = null; if (picked && (picked[2] < .04 || picked[3] < .04)) { picked = null; drawBox(null); } };

// 用課堂的二值化與連通區域方法建議範圍，由使用者決定要不要採用
$("auto1").onclick = async () => {
  const body = new FormData(); body.append("photo", photo, "photo");
  try { const r = await api("/api/process", { method: "POST", body });
    if (!r.box) return toast("找不到明顯的物件範圍，請自己拖曳框選。");
    picked = r.box; drawBox(picked);
  } catch (e) { showProblem(e.message); }
};
$("clear").onclick = () => { picked = null; drawBox(null); };

/* ---------- 辨識 ---------- */
function showProblem(text) { $("result").replaceChildren(el("p", { className: "alert", textContent: text })); }
$("go").onclick = async () => {
  const body = new FormData(); body.append("photo", photo, "photo");
  if (picked) ["x", "y", "w", "h"].forEach((k, i) => body.append(k, Math.round(picked[i] * 1000)));
  $("go").disabled = true; $("go").textContent = "辨識中…";
  try { current = await api("/api/recognize", { method: "POST", body }); showResult(current); refreshBadge(); }
  catch (e) { showProblem(e.message); }
  $("go").disabled = !photo; $("go").textContent = "開始辨識";
};
const pct = v => (v * 100).toFixed(1) + "%";
function showResult(r) {
  const box = $("result"); box.replaceChildren();
  if (r.needs_review) box.append(el("p", { className: "alert", textContent: r.label === "other"
    ? "這不像系統能辨識的三類物品，請人工確認。" : `信心值未達 ${pct(THRESHOLD)}，以下只是參考，請人工確認。` }));
  box.append(el("h2", { textContent: (r.needs_review && r.label !== "other" ? "可能是" : "") + r.rule.name }),
    el("p", { className: "bin", textContent: r.rule.bin }),
    el("ol", {}, ...r.rule.steps.map(s => el("li", { textContent: s }))), el("h3", { textContent: "各類別信心值" }));
  Object.entries(r.scores).sort((a, b) => b[1] - a[1]).forEach(([k, v]) => {
    const fill = el("b"); fill.style.width = pct(v);
    box.append(el("div", { className: "bar" + (k === r.label ? " top" : "") }, el("span", { textContent: RULES[k].name }), el("i", {}, fill), el("span", { textContent: pct(v) })));
  });
  const send = ok => async () => {
    try { await post(`/api/records/${r.id}/feedback`, { correct: ok });
      ask.replaceChildren(el("p", { className: "note", textContent: ok ? "已記錄為正確，謝謝。" : "已送交管理者確認，請先看桶身標示投放。" })); refreshBadge();
    } catch (e) { toast(e.message); }
  };
  const ask = el("div", { className: "row" }, el("span", { textContent: "這個結果正確嗎？" }),
    el("button", { className: "btn", textContent: "正確", onclick: send(true) }), el("button", { className: "btn ghost", textContent: "不正確或不確定", onclick: send(false) }));
  box.append(ask);
  if (innerWidth <= 760) box.scrollIntoView({ behavior: "smooth" });
}

/* ---------- 處理過程 ---------- */
const STAGES = [["gray", "1. 灰階", "每個像素只留下亮度"], ["median", "2. 中值濾波 3×3", "去除零星雜點"], ["mask", "3. 二值化", ""],
  ["clean", "4. 侵蝕後膨脹 3×3", "先去掉小白點，再補回輪廓"], ["regions", "5. 連通區域與面積篩選", "黃色保留、灰色太小、橘紅色為主要物件"]];
let stepRun = 0;
async function runSteps() {
  $("tOut").textContent = $("auto").checked ? "自動" : $("t").value; $("aOut").textContent = $("area").value; $("t").disabled = $("auto").checked;
  if (!photo) return;
  const run = ++stepRun, body = new FormData(); body.append("photo", photo, "photo"); body.append("min_area", $("area").value);
  if (!$("auto").checked) body.append("threshold", $("t").value);
  try {
    const r = await api("/api/process", { method: "POST", body }); if (run !== stepRun) return;
    if ($("auto").checked) { $("tOut").textContent = `自動，${r.threshold}`; $("t").value = r.threshold; }
    $("stepText").textContent = `找到 ${r.regions} 個區域，面積至少 ${r.min_area} 像素的有 ${r.kept} 個，主要物件面積 ${r.main_area} 像素。`;
    $("stageGrid").replaceChildren(...STAGES.map(([k, name, text]) => el("figure", {}, el("img", { src: r.stages[k], alt: name }),
      el("figcaption", {}, el("b", { textContent: name }), k === "mask" ? `亮度大於 ${r.threshold} 為白色` + (r.inverted ? "，因背景較亮已反相" : "") : text))));
  } catch (e) { if (run === stepRun) { $("stepText").textContent = e.message; $("stageGrid").replaceChildren(); } }
}
["t", "area"].forEach(i => $(i).oninput = () => { clearTimeout(runSteps.t); (i === "t" ? $("tOut") : $("aOut")).textContent = $(i).value; runSteps.t = setTimeout(runSteps, 150); });
$("auto").onchange = runSteps;

/* ---------- 紀錄管理 ---------- */
async function refreshBadge() {
  if (!$("badge")) return;
  try { const r = await api("/api/records"); $("badge").textContent = r.pending; $("badge").hidden = !r.pending; } catch {}
}
async function loadRecords() {
  const q = new URLSearchParams({ label: $("fLabel").value, status: $("fStatus").value });
  $("csv").href = "/api/records.csv?" + q;
  let r; try { r = await api("/api/records?" + q); } catch (e) { return toast(e.message); }
  $("badge").textContent = r.pending; $("badge").hidden = !r.pending;
  $("stats").textContent = `共 ${r.total} 筆，${r.pending} 筆待確認。` + (r.checked ? `已確認的 ${r.checked} 筆中，AI 答對 ${r.right} 筆（${pct(r.right / r.checked)}）。` : "");
  if (!r.records.length) return $("list").replaceChildren(el("p", { className: "note", textContent: r.total ? "沒有符合條件的紀錄。" : "還沒有紀錄。辨識照片後會出現在這裡。" }));
  $("list").replaceChildren(...r.records.map(x => {
    const act = (url, data) => async () => { try { await post(url, data()); loadRecords(); } catch (e) { toast(e.message); } };
    const pick = el("select", { ariaLabel: "正確類別" }, ...Object.entries(RULES).map(([k, v]) => el("option", { value: k, textContent: v.name })));
    pick.value = x.final || x.predicted;
    const del = el("button", { className: "btn ghost", textContent: "刪除" });
    del.onclick = () => { del.textContent = "確定刪除"; del.onclick = act(`/api/records/${x.id}/delete`, () => ({})); };
    return el("article", { className: "rec" }, el("img", { src: `/photos/${x.id}.jpg`, alt: "", loading: "lazy" }),
      el("div", {}, el("h3", { textContent: x.final && x.final !== x.predicted ? `${RULES[x.final].name}（AI 判為${RULES[x.predicted].name}）` : RULES[x.predicted].name }),
        el("p", { textContent: `信心值 ${pct(x.confidence)}，${x.created}` }), el("p", { className: x.status === "pending" ? "pending" : "done", textContent: x.status_name })),
      el("div", { className: "acts" }, pick, el("button", { className: "btn", textContent: "儲存類別", onclick: act(`/api/records/${x.id}/correct`, () => ({ label: pick.value })) }), del));
  }), ...(r.matched > r.records.length ? [el("p", { className: "note", textContent: `只顯示最新 ${r.records.length} 筆，其餘請下載 CSV 查看。` })] : []));
}
if ($("admin")) { $("fLabel").onchange = $("fStatus").onchange = loadRecords; refreshBadge(); }
