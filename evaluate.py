"""用自己拍的照片計算準確率與混淆矩陣。

把照片放進以類別命名的資料夾，例如 my_photos/bottle、my_photos/can、my_photos/cup、my_photos/other，
再執行：python evaluate.py my_photos
"""
import sys
from pathlib import Path

import numpy as np

import vision

if len(sys.argv) != 2:
    sys.exit(__doc__)
model, names = vision.Classifier(), vision.CLASSES
cm = np.zeros((4, 4), int)
for i, name in enumerate(names):
    for p in sorted((Path(sys.argv[1]) / name).glob("*")):
        if p.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            continue
        try:
            scores = model.predict(vision.decode(p.read_bytes()))
        except vision.PhotoError as e:
            print(f"略過 {p.name}：{e}")
            continue
        k = int(scores.argmax())
        cm[i, k] += 1
        if k != i:
            print(f"答錯 {name}/{p.name} → {names[k]}（{scores[k]:.1%}）")
if not cm.sum():
    sys.exit("沒有找到照片，請檢查資料夾名稱。")
print("\n列為真實類別，欄為 AI 判斷：", *names)
for i, name in enumerate(names):
    recall = f"{cm[i, i] / cm[i].sum():.1%}" if cm[i].sum() else "無照片"
    print(f"{name:7}", *(f"{v:5}" for v in cm[i]), f"  召回率 {recall}")
print(f"整體準確率 {cm.trace() / cm.sum():.1%}（{cm.sum()} 張）")
