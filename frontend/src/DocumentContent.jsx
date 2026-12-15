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
    const row={page,key:"document:"+page+":"+id,fields:{[kind]:{text,bbox,source,evidence_status:"native_document_content"}}};
    output.push({key:row.key+":"+kind,row,role:kind,field:row.fields[kind]});
  }
  (content.text_items||[]).forEach((item,i)=>add("text:"+i,"text",item.text||"",boxOf(item.bbox||item),{page,text_item_index:i}));
  (content.blocks||[]).forEach((block,i)=>add("block:"+i,block.kind||"block",block.text||"Layout block",boxOf(block.bbox),{page,block_index:i}));
  (content.images||[]).forEach(image=>add("image:"+image.index,"image",image.name||"Embedded image",boxOf(image.bbox),{page,image_index:image.index}));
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
export default function DocumentContent({content,jobId,loading,error,onSelect,onPage,pageCount}){
  const [view,setView]=useState("layout");
  const [query,setQuery]=useState("");
  const evidence=useMemo(()=>contentEvidence(content),[content]);
  const byKey=useMemo(()=>new Map(evidence.map(e=>[e.row.key,e])),[evidence]);
  if(error)return <div className="error">{error}</div>;
  if(!content)return <div className="empty">{loading?"Loading document content…":"Complete processing to view document content."}</div>;
  const select=(id)=>{const e=byKey.get("document:"+content.page+":"+id);if(e)onSelect(e.row,e.role)};
  const matches=t=>!query.trim()||String(t??"").toLowerCase().includes(query.trim().toLowerCase());
  const items=content.text_items||[],blocks=content.blocks||[],images=content.images||[];
  const raw=rawText(content.text)||items.map(i=>rawText(i.text)).join("\n");
  return <div className="tab-content full-content">
    <div className="document-summary"><div><h3>Whole document extraction</h3><p className="muted">Page {content.page} of {pageCount||"—"} · Native content, independent of financial validation</p></div><div className="button-row"><button className="small-button" disabled={content.page<=1} onClick={()=>onPage(content.page-1)}>Previous</button><button className="small-button" disabled={content.page>=pageCount} onClick={()=>onPage(content.page+1)}>Next</button></div></div>
    <div className="content-counts"><span>{items.length} text items</span><span>{blocks.length} layout blocks</span><span>{images.length} embedded images</span><span>{content.vector_graphics?.shapes?.length??0} vector shapes</span></div>
    <div className="content-switch">{[["layout","Layout"],["text","Full text"],["items","Text evidence"],["images","Images & graphics"],["metadata","Metadata"]].map(([k,v])=><button key={k} className={"small-button "+(view===k?"content-active":"")} onClick={()=>setView(k)}>{v}</button>)}</div>
    {view!=="metadata"&&view!=="images"&&<input aria-label="Search page content" placeholder="Filter text, headings and blocks…" value={query} onChange={e=>setQuery(e.target.value)}/>}
    {view==="layout"&&<>
      <p className="muted">Native block order is retained. Text evidence below includes items not assigned to any block. Header/footer labels are shown when supplied by the parser, not guessed.</p>
      {blocks.filter(b=>matches(JSON.stringify(b))).map((b,i)=>{const index=blocks.indexOf(b);return <article className="document-block" key={index}><button className="block-title" onClick={()=>select("block:"+index)}><span>{label(b.kind||"block")}</span><small>Block {index+1} · locate source</small></button>{Array.isArray(b.rows)?<Table block={b}/>:<p className="native-text">{rawText(b.text)||((b.lines||[]).map(l=>typeof l==="string"?l:rawText(l?.text)).join("\n"))||"No block text; see source geometry."}</p>}</article>})}
      {!blocks.length&&<p className="notice">No layout blocks returned. Complete native page text is available below.</p>}
      <details open><summary>Complete page text (including non-table content)</summary><pre className="full-text">{query?raw.split("\n").filter(matches).join("\n"):raw}</pre></details>
      <details><summary>All native text items ({items.length}) — includes unassigned text</summary><div className="text-evidence-list">{items.map((item,i)=>({item,i})).filter(({item})=>matches(item.text)).map(({item,i})=><button key={i} className="text-item" onClick={()=>select("text:"+i)}><span>{rawText(item.text)||"Empty text item"}</span><small>#{i+1}</small></button>)}</div></details>
      <h3>Embedded images</h3><ImageGrid images={images} jobId={jobId} select={select}/>
    </>}
    {view==="text"&&<pre className="full-text">{query?raw.split("\n").filter(matches).join("\n"):raw||"No text returned."}</pre>}
    {view==="items"&&<div className="text-evidence-list">{items.map((item,i)=>({item,i})).filter(({item})=>matches(item.text)).map(({item,i})=><button key={i} className="text-item" onClick={()=>select("text:"+i)}><span>{rawText(item.text)||"Empty text item"}</span><small>#{i+1}{boxOf(item.bbox||item)?" · locate source": " · no geometry"}</small></button>)}</div>}
    {view==="images"&&<><ImageGrid images={images} jobId={jobId} select={select}/>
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
