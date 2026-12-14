"""Generate a synthetic image-only invoice PDF and matching transcription."""
from pathlib import Path
import json
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
lines = ["SAMPLE INVOICE", "Invoice: INV-1001", "Date: 2026-12-14",
         "Description    Qty    Price    Amount", "Paper           2      10.00    20.00",
         "Ink             1      30.00    30.00", "Subtotal: 50.00",
         "Tax: 6.00", "Total: 56.00"]
img = Image.new("RGB", (1700, 2200), "white")
draw = ImageDraw.Draw(img)
try:
    font = ImageFont.truetype("DejaVuSansMono.ttf", 42)
except OSError:
    font = ImageFont.load_default(size=42)
for i, line in enumerate(lines):
    draw.text((100, 100 + i * 90), line, fill="black", font=font)
src = ROOT / "input" / "sample_invoice.pdf"
truth = ROOT / "ground_truth" / "sample_invoice.pdf.json"
src.parent.mkdir(exist_ok=True)
truth.parent.mkdir(exist_ok=True)
img.save(src, "PDF", resolution=200)
truth.write_text(json.dumps({"pages": {"1": "\n".join(lines)}}, indent=2), encoding="utf-8")
print(src)
print(truth)
