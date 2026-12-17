import React,{useMemo,useState} from "react";
import {useResource} from "./api.js";
import {label,validBox} from "./model.mjs";

export function boxOf(value){
  if(validBox(value))return value;
  if(!value||typeof value!=="object")return null;
  if([value.x,value.y,value.width,value.height].every(Number.isFinite)){
    const b=[value.x,value.y,value.x+value.width,value.y+value.height];return validBox(b)?b:null;
  }
  if([value.left,value.top,value.right,value.bottom].every(Number.isFinite)){
    const b=[value.left,value.top,value.right,value.bottom];return validBox(b)?b:null;
  }
  return null;
}
export function contentEvidence(content){
  if(!content)return [];
  const page=content.page;
  const output=[];
  function add(id,kind,text,bbox,source){
    if(!bbox)return;
    const row={page,key:"document:"+page+":"+id,fields:{[kind]:{text,bbox,source,evidence_status:kind==="derived_cell"?(Object.keys(source||{}).some(k=>k.endsWith("_indices"))?"fragment_union":"derived_source_geometry"):kind==="graphic_candidate"?"original_graphic_region":"native_document_content"}}};
    output.push({key:row.key+":"+kind,row,role:kind,field:row.fields[kind]});
  }
  (content.text_items||[]).forEach((item,i)=>add("text:"+i,"text",item.text||"",boxOf(item.bbox||item),{page,text_item_index:i}));
  (content.blocks||[]).forEach((block,i)=>add("block:"+i,block.kind||"block",block.text||"Layout block",boxOf(block.bbox),{page,block_index:i}));
  (content.images||[]).forEach(image=>add("image:"+image.index,"image",image.name||"Embedded image",boxOf(image.bbox),{page,image_index:image.index}));
  for(const table of content.reconstructed_tables||[]){
    for(const [section,rows] of [["header",[table.header]],["row",table.rows||[]],["unassigned",(table.unassigned||[]).map(r=>r.items)]]){
      rows.forEach((row,i)=>(row||[]).forEach((c,j)=>add("spatial:"+table.id+":"+section+":"+i+":"+j,"derived_cell",c.text,boxOf(c.bbox),c.source)));
    }
  }
  (content.table_regions||[]).forEach(r=>add("region:"+r.id,"table_region",r.kind||"Table region",boxOf(r.bbox),{page,region_id:r.id}));
  (content.logo_candidates||[]).forEach(g=>add("graphic:"+g.id,"graphic_candidate","Header graphic candidate",boxOf(g.bbox),{page,graphic_id:g.id}));
  (content.vector_graphics?.shapes||[]).forEach((shape,i)=>add("shape:"+i,"vector_shape","Vector shape",boxOf(shape.bbox),{page,shape_index:i}));
  (content.form_fields||[]).forEach((f,i)=>add("form:"+i,"form_field",String(f.value??f.name??"Form field"),boxOf(f.rect||f.bbox),{page,form_field_index:i}));
  (content.annotations||[]).forEach((f,i)=>add("annotation:"+i,"annotation",String(f.contents??f.subtype??"Annotation"),boxOf(f.rect||f.bbox),{page,annotation_index:i}));
  return output;
}
const rawText=v=>typeof v==="string"?v:typeof v==="number"?String(v):"";
function Table({block}){
  const header=Array.isArray(block.header)?block.header:[];
  const rows=Array.isArray(block.rows)?block.rows:[];
  const render=(cell,i,Tag)=> <Tag key={i} colSpan={Math.max(1,Math.min(100,Number(cell?.colspan??cell?.col_span)||1))} rowSpan={Math.max(1,Math.min(100,Number(cell?.rowspan??cell?.row_span)||1))}>{rawText(cell?.text??cell)}</Tag>;
  return <div className="native-table-scroll"><table className="native-table">{header.length>0&&<thead><tr>{header.map((c,i)=>render(c,i,"th"))}</tr></thead>}<tbody>{rows.map((row,i)=><tr key={i}>{(Array.isArray(row)?row:Array.isArray(row?.cells)?row.cells:[]).map((c,j)=>render(c,j,"td"))}</tr>)}</tbody></table></div>;
}
function ReconstructedTable({table,select}){
  const render=(cell,section,i,j,Tag)=> <Tag key={j}>{cell.bbox?
    <button className="field-button source-value" onClick={()=>select("spatial:"+table.id+":"+section+":"+i+":"+j)}>{cell.text}</button>:
    <span className="source-value">{cell.text||"—"}</span>}</Tag>;
  return <article className="document-block">
    <div className="block-title"><span>{table.role==="remittance_candidate"?"Separate remittance section":table.role==="transaction_candidate"?"Reconstructed transaction table":"Reconstructed table"}</span>
      <small>{table.rows.length} rows · {table.source_kind==="pdf_words"?"Digital PDF word evidence":table.source_kind==="region_ocr"?"Targeted OCR word evidence":"Native text evidence"}</small></div>
    <div className="native-table-scroll"><table className="native-table"><thead><tr>{table.header.map((c,j)=>render(c,"header",0,j,"th"))}</tr></thead>
      <tbody>{table.rows.map((row,i)=><tr key={i}>{row.map((c,j)=>render(c,"row",i,j,"td"))}</tr>)}</tbody></table></div>
    {table.issues?.length>0&&<p className="notice">Review: {table.issues.map(label).join(", ")}.</p>}
    {(table.unassigned||[]).map((entry,i)=><div key={i} className="notice">Unassigned evidence · row {entry.row_index+1}: {entry.items.map((c,j)=>
      <button key={j} className="field-button source-value" onClick={()=>select("spatial:"+table.id+":unassigned:"+i+":"+j)}>{c.text}</button>)}</div>)}
  </article>;
}
function GraphicCandidates({graphics,jobId,select}){
  if(!graphics.length)return null;
  return <><h3>Header graphic / logo candidates</h3><p className="muted">Cropped directly from the original PDF. Verify the complete logo visually.</p>
    <div className="image-grid">{graphics.map(g=><article className="image-card" key={g.id}>
      <img loading="lazy" src={"/api/jobs/"+jobId+"/graphics/"+g.id} alt="Original header graphic candidate"/>
      <button className="text-item" onClick={()=>select("graphic:"+g.id)}>Locate candidate<small>{g.width} × {g.height} px</small></button>
      <a download={"graphic-"+g.id+".png"} href={"/api/jobs/"+jobId+"/graphics/"+g.id}>Download crop</a>
    </article>)}</div></>;
}
export default function DocumentContent({content,jobId,loading,error,onSelect,onPage,pageCount}){
  const [view,setView]=useState("layout");
  const [query,setQuery]=useState("");
  const evidence=useMemo(()=>contentEvidence(content),[content]);
  const byKey=useMemo(()=>new Map(evidence.map(e=>[e.row.key,e])),[evidence]);
  if(error)return <div className="error">{error}</div>;
  if(!content)return <div className="empty">{loading?"Loading document content…":"Complete processing to view document content."}</div>;
  const select=(id)=>{const e=byKey.get("document:"+content.page+":"+id);if(e)onSelect(e.row,e.role)};
  const matches=t=>!query.trim()||String(t??"").toLowerCase().includes(query.trim().toLowerCase());
  const items=content.text_items||[],blocks=content.blocks||[],images=content.images||[],reconstructed=content.reconstructed_tables||[],graphics=content.logo_candidates||[];
  const raw=rawText(content.text)||items.map(i=>rawText(i.text)).join("\n");
  return <div className="tab-content full-content">
    <div className="document-summary"><div><h3>Whole document extraction</h3><p className="muted">Page {content.page} of {pageCount||"—"} · Native content, independent of financial validation</p></div><div className="button-row"><button className="small-button" disabled={content.page<=1} onClick={()=>onPage(content.page-1)}>Previous</button><button className="small-button" disabled={content.page>=pageCount} onClick={()=>onPage(content.page+1)}>Next</button></div></div>
    <div className="content-counts"><span>{items.length} text items</span><span>{blocks.length} layout blocks</span><span>{images.length} embedded images</span><span>{content.vector_graphics?.shapes?.length??0} vector shapes</span></div>
    <div className="content-switch">{[["layout","Layout"],["text","Full text"],["items","Text evidence"],["images","Images & graphics"],["metadata","Metadata"]].map(([k,v])=><button key={k} className={"small-button "+(view===k?"content-active":"")} onClick={()=>setView(k)}>{v}</button>)}</div>
    {view!=="metadata"&&view!=="images"&&<input aria-label="Search page content" placeholder="Filter text, headings and blocks…" value={query} onChange={e=>setQuery(e.target.value)}/>}
    {view==="layout"&&<>
      <p className="muted">Derived tables are separate from immutable native blocks and financial approval. Click reconstructed cells to locate observed evidence.</p>
      {!content.automatic_analysis_ready&&<p className="notice">Waiting for automatic spatial analysis.</p>}
      {content.automatic_analysis_ready&&!reconstructed.length&&<p className="notice">No derived table candidate was produced. The original layout below is uncorrected; inspect Agent analysis for repair diagnostics.</p>}
      {reconstructed.filter(t=>matches(JSON.stringify(t))).map(t=><ReconstructedTable key={t.id} table={t} select={select}/>)}
      <details open={!reconstructed.length}><summary>Original native layout ({blocks.length} blocks)</summary>
      {blocks.filter(b=>matches(JSON.stringify(b))).map((b,i)=>{const index=blocks.indexOf(b);return <article className="document-block" key={index}><button className="block-title" onClick={()=>select("block:"+index)}><span>{label(b.kind||"block")}</span><small>Block {index+1} · locate source</small></button>{Array.isArray(b.rows)?<Table block={b}/>:<p className="native-text">{rawText(b.text)||((b.lines||[]).map(l=>typeof l==="string"?l:rawText(l?.text)).join("\n"))||"No block text; see source geometry."}</p>}</article>})}
      {!blocks.length&&<p className="notice">No layout blocks returned. Complete native page text is available below.</p>}
      </details>
      <details open={!reconstructed.length}><summary>Complete page text (including non-table content)</summary><pre className="full-text">{query?raw.split("\n").filter(matches).join("\n"):raw}</pre></details>
      <details><summary>All native text items ({items.length}) — includes unassigned text</summary><div className="text-evidence-list">{items.map((item,i)=>({item,i})).filter(({item})=>matches(item.text)).map(({item,i})=><button key={i} className="text-item" onClick={()=>select("text:"+i)}><span>{rawText(item.text)||"Empty text item"}</span><small>#{i+1}</small></button>)}</div></details>
      <GraphicCandidates graphics={graphics} jobId={jobId} select={select}/>
      <h3>Embedded images</h3><ImageGrid images={images} jobId={jobId} select={select}/>
    </>}
    {view==="text"&&<pre className="full-text">{query?raw.split("\n").filter(matches).join("\n"):raw||"No text returned."}</pre>}
    {view==="items"&&<div className="text-evidence-list">{items.map((item,i)=>({item,i})).filter(({item})=>matches(item.text)).map(({item,i})=><button key={i} className="text-item" onClick={()=>select("text:"+i)}><span>{rawText(item.text)||"Empty text item"}</span><small>#{i+1}{boxOf(item.bbox||item)?" · locate source": " · no geometry"}</small></button>)}</div>}
    {view==="images"&&<><GraphicCandidates graphics={graphics} jobId={jobId} select={select}/><ImageGrid images={images} jobId={jobId} select={select}/>
      <p className="muted">Embedded raster images are separate from vector artwork. Use Capture region in the original PDF viewer to download a logo or illustration that is vector artwork or part of a scanned page.</p>
      {content.image_error_count>0&&<p className="notice">Image decode errors reported for this document: {content.image_error_count}</p>}
      <h3>Vector artwork</h3><p>{content.vector_graphics?.shapes?.length??0} shapes · {content.vector_graphics?.lines?.length??0} lines</p>
      <div className="text-evidence-list">{(content.vector_graphics?.shapes||[]).map((s,i)=><button key={i} className="text-item" onClick={()=>select("shape:"+i)}>Vector shape {i+1}<small>{s.fill_color||s.stroke_color||"Locate source"}</small></button>)}</div></>}
    {view==="metadata"&&<>{[["Content bounds",content.content_bounds],["Form fields",content.form_fields],["Annotations",content.annotations],["Tagged structure",content.structure_tree]].map(([name,data])=><details key={name}><summary>{name}</summary><pre className="full-text">{data==null?"Not returned by parser":JSON.stringify(data,null,2)}</pre></details>)}<h3>Form field evidence</h3>{(content.form_fields||[]).map((f,i)=><button key={i} className="text-item" onClick={()=>select("form:"+i)}>{f.name||"Form field"} · {String(f.value??"")}</button>)}<h3>Annotation evidence</h3>{(content.annotations||[]).map((f,i)=><button key={i} className="text-item" onClick={()=>select("annotation:"+i)}>{f.contents||f.subtype||"Annotation"}</button>)}</>}
    {!content.image_extraction_enabled&&!images.length&&<p className="notice">No image metadata was returned. Older jobs used the fast profile; create a new session and process the PDF again for full extraction. A PDF can also contain no embedded raster images.</p>}
  </div>
}
function ImageGrid({images,jobId,select}){
  return images.length?<div className="image-grid">{images.map(image=><article className="image-card" key={image.index}>{image.available?<img loading="lazy" src={"/api/jobs/"+jobId+"/images/"+image.index} alt={image.name||"Extracted embedded image"}/>:<div className="image-unavailable">Raster file unavailable</div>}<button className="text-item" onClick={()=>select("image:"+image.index)}>{image.name||"Image "+image.index}<small>{image.width??"?"} × {image.height??"?"} px · locate source</small></button>{image.available&&<a download href={"/api/jobs/"+jobId+"/images/"+image.index}>Download image</a>}</article>)}</div>:<p className="muted">No embedded raster images returned for this page.</p>
}
