"""Local, optional inspection artifacts; no rendering or OCR is repeated."""
import csv
import html
from pathlib import Path
from .quality import valid
from .semantic import clean

ROLES=("date","activity","reference","due_date","invoice_amount","payment","balance")


def safe_csv(text):
    # Prevent formula injection when opening untrusted document text in Excel.
    text=str(text or "")
    return "'"+text if text.lstrip().startswith(("=","+","-","@")) or text.startswith(("\t","\r","\n")) else text


def export_csv(path,canonical):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",newline="",encoding="utf-8-sig") as stream:
        w=csv.writer(stream)
        w.writerow(["statement","row_id","page","transaction_type",*ROLES,"financial_status","status","advisories","issues"])
        for j,statement in enumerate(canonical["statements"],1):
            for row in statement["rows"]:
                values=[safe_csv(row["fields"].get(k,{}).get("text","")) for k in ROLES]
                w.writerow([j,row["id"],row["page"],row["transaction_type"],*values,row["financial_status"],row["status"],
                            safe_csv(";".join(row["advisories"])),safe_csv(";".join(row["issues"]))])
    return path


def export_svg(folder,canonical,pages):
    """True source-coordinate diagram (not a rendered PDF); dashed orange = shared span."""
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    lookup={p["page"]:p for p in pages}
    by_page={}
    for statement in canonical["statements"]:
        for row in statement["rows"]:
            by_page.setdefault(row["page"],[]).append(row)
    outputs=[]
    for n,rows in sorted(by_page.items()):
        p=lookup[n]
        width,height=p["width"],p["height"]
        if width<=0 or height<=0:
            continue
        parts=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height+26}">',
               f'<rect width="{width}" height="{height+26}" fill="white"/>',
               '<text x="5" y="12" font-size="9" fill="#333">Source coordinate map: green = field box; orange dashed = shared source span</text>',
               '<g transform="translate(0 26)">']
        shared=set()
        for row in rows:
            for role,f in row["fields"].items():
                b=f.get("bbox")
                if not valid(b):
                    continue
                coarse=f["evidence_status"]=="shared_source_span"
                if coarse and tuple(b) in shared:
                    continue
                if coarse:
                    shared.add(tuple(b))
                color="#b45309" if coarse else "#15803d"
                dash=' stroke-dasharray="3 2"' if coarse else ''
                x,y,x2,y2=b
                parts.append(f'<rect x="{x}" y="{y}" width="{x2-x}" height="{y2-y}" fill="none" stroke="{color}" stroke-width=".6"{dash}><title>{html.escape(row["id"]+" "+role+" "+f["text"])}</title></rect>')
            y=row["y"]
            parts.append(f'<text x="2" y="{y}" font-size="5" fill="#475569">{html.escape(row["id"].split(":")[-1])}</text>')
        parts.append("</g></svg>")
        path=folder/f"page_{n:04d}_canonical.svg"
        path.write_text("\n".join(parts),encoding="utf-8")
        outputs.append(path)
    return outputs


def overlay_png(folder,canonical,pages,preview_dir):
    """Optional real-page overlay, using already generated screenshots only."""
    from PIL import Image,ImageDraw
    folder,preview_dir=Path(folder),Path(preview_dir)
    folder.mkdir(parents=True,exist_ok=True)
    by_page={}
    for stmt in canonical["statements"]:
        for row in stmt["rows"]:
            by_page.setdefault(row["page"],[]).append(row)
    outputs=[]
    for p in pages:
        n=p["page"]
        source=preview_dir/f"page_{n:04d}.png"
        if n not in by_page or not source.is_file() or p["width"]<=0 or p["height"]<=0:
            continue
        with Image.open(source) as image:
            img=image.convert("RGB")
        draw=ImageDraw.Draw(img)
        sx,sy=img.width/p["width"],img.height/p["height"]
        for row in by_page[n]:
            for field in row["fields"].values():
                b=field.get("bbox")
                if valid(b):
                    xy=[round(v*(sx if i%2==0 else sy)) for i,v in enumerate(b)]
                    draw.rectangle(xy,outline="#b45309" if field["evidence_status"]=="shared_source_span" else "#15803d",width=2)
        path=folder/f"page_{n:04d}_canonical.png"
        img.save(path)
        outputs.append(path)
    return outputs
