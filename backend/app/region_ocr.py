"""Bounded subprocess adapter for the installed local LiteParse/OCRia backend.

Receives only a temporary image-backed cropped PDF. Emits actual word boxes,
never invented locations. The parent enforces a timeout and validates geometry.
"""
import json
import sys
from pathlib import Path


def main():
    source,output=sys.argv[1:3]
    from liteparse import LiteParse
    result=LiteParse(ocr_backend="ocria-nano",dpi=250,num_workers=1,max_pages=1,
                     emit_word_boxes=True,preserve_very_small_text=True).parse(source)
    if len(result.pages)!=1:
        raise ValueError("Expected one cropped page")
    page=result.pages[0]
    words=[]
    for item in page.text_items:
        for w in item.words or []:
            words.append({"text":w.text,"x":w.x,"y":w.y,"width":w.width,"height":w.height})
            if len(words)>15000:raise ValueError("Word limit")
    # Geometry must be explicitly reported by the parser, not guessed.
    width=getattr(page,"width",None);height=getattr(page,"height",None)
    if not isinstance(width,(int,float)) or not isinstance(height,(int,float)):
        raise ValueError("Missing crop geometry")
    Path(output).write_text(json.dumps({"width":width,"height":height,"words":words},allow_nan=False),encoding="utf-8")

if __name__=="__main__":main()
