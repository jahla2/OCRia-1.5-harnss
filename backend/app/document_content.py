"""Source-backed document view, separate from financial reconstruction."""
import math
from pathlib import Path
from harness import read_json,file_hash
from .db import Conflict,Missing

IMAGE_TYPES={".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp",".gif":"image/gif",".bmp":"image/bmp"}

def native_for(store,jid):
    result=store.result(jid)
    folder=store.artifacts(jid,create=False)
    path=folder/"native.json"
    if not path.is_file() or file_hash(path)!=result["native_sha256"]:
        raise Conflict("Native artifact unavailable or identity changed")
    return read_json(path),folder

def image_file(folder,images,index):
    if index<0 or index>=len(images):
        raise Missing("Image not found")
    image=images[index]
    if not isinstance(image,dict):
        raise Missing("Invalid image metadata")
    # Duplicates can reference a single stored original. Resolve at most one
    # canonical link; never serve an arbitrary path supplied by PDF metadata.
    if image.get("duplicate_of"):
        image=next((i for i in images if isinstance(i,dict) and i.get("id")==image["duplicate_of"]),{})
    root=(folder/"images").resolve()
    for value in (image.get("path"),image.get("name")):
        if not isinstance(value,str) or not value:
            continue
        # CLI paths may be absolute or relative to its output directory.
        name=value.replace("\\","/").rsplit("/",1)[-1]
        if not name or name in (".",".."):
            continue
        path=(root/name).resolve()
        if path.parent==root and path.is_file() and path.suffix.lower() in IMAGE_TYPES:
            return path,IMAGE_TYPES[path.suffix.lower()]
    raise Missing("Extracted raster file unavailable")

def public_image(folder,images,index):
    raw=images[index]
    if not isinstance(raw,dict):
        return None
    meta={k:raw[k] for k in ("id","name","page","bbox","width","height","rotation","format","duplicate_of") if k in raw}
    meta["index"]=index
    try:
        image_file(folder,images,index)
        meta["available"]=True
    except Missing:
        meta["available"]=False
    return meta

def document_page(native,folder,page_number):
    page=next((p for p in native.get("pages",[]) if p.get("page")==page_number),None)
    if page is None:
        raise Missing("Page not found")
    images=native.get("images") or []
    public=[public_image(folder,images,i) for i,image in enumerate(images)
            if isinstance(image,dict) and image.get("page")==page_number]
    # Preserve all native text items, even items not included in layout blocks.
    # Headers/footers are not inferred from financial rows.
    return {"page":page_number,"width":page.get("width"),"height":page.get("height"),
            "text":page.get("text"),"text_items":page.get("text_items") or [],
            "blocks":page.get("blocks") or [],"images":public,
            "image_extraction_enabled":"images" in native,
            "image_error_count":native.get("image_error_count",0),
            "vector_graphics":page.get("vector_graphics"),
            "content_bounds":page.get("content_bounds"),
            "annotations":page.get("annotations"),
            "form_fields":page.get("form_fields"),
            "structure_tree":page.get("structure_tree")}
