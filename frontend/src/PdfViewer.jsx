import React,{useEffect,useRef,useState} from "react";
import {getDocument,GlobalWorkerOptions} from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import {compatibleGeometry,evidenceOnPage,label} from "./model.mjs";
import {Icon} from "./icons.jsx";
GlobalWorkerOptions.workerSrc=workerUrl;

export default function PdfViewer({documentId,pages,rows,documentEvidence,selected,page,setPage,onSelect}){
  const [doc,setDoc]=useState(null),[error,setError]=useState(""),[renderError,setRenderError]=useState("");
  const [scale,setScale]=useState(1),[size,setSize]=useState(null),[allBoxes,setAllBoxes]=useState(true);
  const [available,setAvailable]=useState(460);
  const host=useRef(null),surface=useRef(null),scroll=useRef(null);
  useEffect(()=>{
    if(!scroll.current)return;
    const element=scroll.current;
    const update=()=>setAvailable(Math.max(160,element.clientWidth-30));
    update();
    const observer=new ResizeObserver(update);
    observer.observe(element);
    return()=>observer.disconnect();
  },[]);
  useEffect(()=>{
    let live=true;setDoc(null);setError("");setSize(null);
    if(!documentId)return;
    const task=getDocument({url:"/api/documents/"+encodeURIComponent(documentId)+"/file",
      cMapUrl:"/pdf-assets/cmaps/",cMapPacked:true,standardFontDataUrl:"/pdf-assets/standard_fonts/",
      wasmUrl:"/pdf-assets/wasm/",iccUrl:"/pdf-assets/iccs/",isEvalSupported:false,enableXfa:false});
    task.promise.then(value=>{if(live)setDoc(value)}).catch(e=>{if(live)setError(e.message||"PDF could not be opened")});
    return()=>{live=false;task.destroy().catch(()=>{});};
  },[documentId]);
  useEffect(()=>{
    if(doc&&page>doc.numPages)setPage(doc.numPages);
  },[doc,page,setPage]);
  useEffect(()=>{
    if(!doc||!host.current||page<1||page>doc.numPages)return;
    let live=true,task;
    const node=host.current;
    setSize(null);setRenderError("");node.replaceChildren();
    (async()=>{
      try{
        const pdfPage=await doc.getPage(page);
        if(!live)return;
        const original=pdfPage.getViewport({scale:1});
        const viewport=pdfPage.getViewport({scale:Math.min(2.5,available/original.width)*scale});
        const device=Math.min(window.devicePixelRatio||1,2);
        // Cap individual canvas allocation on unusually large document pages.
        const pixelRatio=Math.min(device,Math.sqrt(16000000/(viewport.width*viewport.height)));
        const canvas=document.createElement("canvas");
        canvas.width=Math.max(1,Math.floor(viewport.width*pixelRatio));
        canvas.height=Math.max(1,Math.floor(viewport.height*pixelRatio));
        canvas.style.width=viewport.width+"px";canvas.style.height=viewport.height+"px";
        task=pdfPage.render({canvas,viewport,transform:pixelRatio===1?null:[pixelRatio,0,0,pixelRatio,0,0]});
        await task.promise;
        if(!live)return;
        node.replaceChildren(canvas);
        setSize({width:viewport.width,height:viewport.height,original:{width:original.width,height:original.height},rotation:original.rotation,page});
      }catch(e){
        if(live&&e.name!=="RenderingCancelledException")setRenderError(e.message||"PDF rendering failed");
      }
    })();
    return()=>{live=false;task?.cancel();};
  },[doc,page,scale,available]);
  const native=pages?.find(p=>p.page===page);
  const canDraw=size?.page===page&&compatibleGeometry(native,size.original)&&size.rotation===0;
  const evidence=canDraw?(documentEvidence===null||documentEvidence===undefined?evidenceOnPage(rows,page):documentEvidence.filter(e=>e.row.page===page)):[];
  const visible=evidence.filter(e=>allBoxes||e.key===selected?.key).sort((a,b)=>Number(a.key===selected?.key)-Number(b.key===selected?.key));
  useEffect(()=>{
    if(!selected||selected.row.page!==page||!size||!canDraw)return;
    const el=surface.current?.querySelector("[data-selected='true']");
    el?.scrollIntoView({block:"nearest",inline:"nearest",behavior:"smooth"});
  },[selected,page,size,canDraw]);
  return <section className="panel pdf-panel">
    <div className="panel-head"><div><h2>Source document</h2><small>Original PDF · never modified</small></div>
      <a className="icon-button" href={"/api/documents/"+documentId+"/file"} target="_blank" rel="noreferrer" title="Open original PDF"><Icon name="file"/></a></div>
    <div className="pdf-tools">
      <button className="icon-button" disabled={page<=1||!doc} onClick={()=>setPage(p=>p-1)} aria-label="Previous page"><Icon name="left"/></button>
      <span className="tabular">Page {page} / {doc?.numPages??"—"}</span>
      <button className="icon-button" disabled={!doc||page>=doc.numPages} onClick={()=>setPage(p=>p+1)} aria-label="Next page"><Icon name="right"/></button>
      <span className="grow"/>
      <button className="small-button" disabled={scale<=.5} onClick={()=>setScale(v=>Math.max(.5,v-.25))}>−</button>
      <button className="small-button" title="Fit page width" onClick={()=>setScale(1)}>{scale===1?"Fit":Math.round(scale*100)+"%"}</button>
      <button className="small-button" disabled={scale>=2} onClick={()=>setScale(v=>Math.min(2,v+.25))}>+</button>
    </div>
    <div ref={scroll} className="pdf-scroll">
      {error||renderError?<div className="empty"><Icon name="warning" size={24}/><p>{error||renderError}</p><a href={"/api/documents/"+documentId+"/file"} target="_blank" rel="noreferrer">Open original PDF</a></div>:null}
      {!error&&!renderError&&!size&&<div className="loading-label">Rendering page…</div>}
      <div ref={surface} className="pdf-surface" style={size?{width:size.width,height:size.height}:undefined}>
        <div ref={host} className="canvas-host"/>
        {canDraw&&<svg className="evidence-layer" viewBox={"0 0 "+native.width+" "+native.height} preserveAspectRatio="none" aria-label="Extracted source evidence">
          {visible.map(e=>{const b=e.field.bbox;const chosen=e.key===selected?.key;
            return <rect key={e.key} x={b[0]} y={b[1]} width={b[2]-b[0]} height={b[3]-b[1]}
              className={(e.field.evidence_status==="shared_source_span"?"coarse-box":"exact-box")+(chosen?" chosen-box":"")}
              data-selected={chosen} onClick={()=>onSelect(e.row,e.role)}><title>{label(e.role)+": "+e.field.text}</title></rect>
          })}
        </svg>}
      </div>
    </div>
    <div className="pdf-footer"><label className="inline"><input type="checkbox" checked={allBoxes} onChange={e=>setAllBoxes(e.target.checked)}/>{documentEvidence!=null?"All document boxes":"All field boxes"}</label>
      <span><i className="legend exact"/>{documentEvidence!=null?"Native content":"Direct / refined"} {documentEvidence==null&&<><i className="legend coarse"/>Shared span</>}</span></div>
    {native&&size&&!canDraw&&<p className="notice">Overlay hidden: rotated page or source dimensions differ. Verify the original PDF manually.</p>}
    {selected&&<div className="evidence-details"><span className="eyebrow">SELECTED FIELD</span><strong>{label(selected.role)} · {selected.field.text}</strong>
      <small>{label(selected.field.evidence_status)} · page {selected.row.page}</small>
      <code>{JSON.stringify(selected.field.source??{})}</code>
      {selected.field.evidence_status==="shared_source_span"&&<small>Box covers a source span, not an exact individual value.</small>}</div>}
  </section>;
}
