import React,{useState} from "react";

export function sourceEvidence(data,page){
  const out=[];
  for(const t of [...(data?.reconstructed_tables||[]),...(data?.tables||[])]){
    if(t.page!==page)continue;
    for(const [section,rows] of [["header",[t.header]],["rows",t.rows||[]],["unassigned",(t.unassigned||[]).map(r=>r.items)]]){
      rows.forEach((row,i)=>(row||[]).forEach((cell,j)=>{
        if(!cell?.bbox)return;
        out.push(asEvidence(t,cell,section,i,j));
      }));
    }
  }
  return out;
}
function asEvidence(t,c,section,i,j){
  const row={page:t.page,key:t.id+":"+section+":"+i+":"+j,fields:{source:{text:c.text,bbox:c.bbox,source:c.source,evidence_status:t.kind==="reconstructed_table"?(c.geometry_status||"derived_source_geometry"):"native_document_content"}}};
  return {row,role:"source",key:row.key+":source",field:row.fields.source};
}
export default function SourceTables({resource,selected,onSelect,page,showFinancial,setShowFinancial}){
  const [q,setQ]=useState(""),[pageOnly,setPageOnly]=useState(false),[showNative,setShowNative]=useState(false);
  const reconstructed=(resource.data?.reconstructed_tables||[]).filter(t=>!pageOnly||t.page===page);
  const native=(resource.data?.tables||[]).filter(t=>!pageOnly||t.page===page);
  const tables=[...reconstructed,...(showNative||!reconstructed.length?native:[])];
  const search=q.trim().toLowerCase();
  function match(row){return !search||row.some(c=>String(c.text??"").toLowerCase().includes(search))}
  function renderCell(t,c,section,i,j,Tag){
    const e=asEvidence(t,c,section,i,j);
    return <Tag key={j} colSpan={c.colspan||1} rowSpan={c.rowspan||1}>
      {c.bbox?<button className={"field-button source-value "+(selected?.key===e.key?"selected-field":"")} onClick={()=>onSelect(e.row,e.role)}>{c.text}</button>:<span className="source-value">{c.text}</span>}
    </Tag>;
  }
  return <div className="tab-content source-tables">
    <div className="button-row"><button className={"small-button "+(!showFinancial?"content-active":"")} onClick={()=>setShowFinancial(false)}>Source tables</button><button className={"small-button "+(showFinancial?"content-active":"")} onClick={()=>setShowFinancial(true)}>Financial interpretation</button></div>
    <p className="muted">Derived candidates from observed geometry; financial interpretation remains separate.</p>
    {resource.data&&!resource.data.automatic_analysis_ready&&<p className="notice">Automatic reconstruction is pending. Native parser output below is not corrected.</p>}
    {resource.data?.automatic_analysis_ready&&!reconstructed.length&&<p className="notice">No reconstructed candidate was produced for this view. Native tables are uncorrected; check Agent analysis for repair diagnostics.</p>}
    {reconstructed.length>0&&<label className="inline"><input type="checkbox" checked={showNative} onChange={e=>setShowNative(e.target.checked)}/>Show original native tables ({native.length})</label>}
    <div className="table-tools"><input value={q} onChange={e=>setQ(e.target.value)} placeholder="Search source values" aria-label="Search source tables"/><label className="inline"><input type="checkbox" checked={pageOnly} onChange={e=>setPageOnly(e.target.checked)}/>Page {page} only</label></div>
    {resource.error&&<p className="error">{resource.error}</p>}
    {resource.loading&&!resource.data&&<p>Loading original tables…</p>}
    {resource.data&&!tables.length&&<p className="notice">No structured source table was returned. Inspect Document → Full text or Text evidence. Financial rows are not substituted for source values.</p>}
    {tables.map(t=><article className="document-block" key={t.id}>
      <div className="block-title"><span>Page {t.page} · {t.kind==="reconstructed_table"?(t.role==="remittance_candidate"?"Separate remittance candidate":t.role==="transaction_candidate"?"Reconstructed transaction candidate":"Reconstructed table candidate"):t.kind==="native_table"?"Native table":t.kind==="source_geometry"?"Source text grouped by observed geometry":"Unresolved native grid"}</span><small>{t.rows.length} rows{t.columns?.length?" · "+t.columns.length+" columns":""}{t.suggested_role?" · "+t.suggested_role.replaceAll("_"," ")+" (suggested)":""}</small></div>
      {t.kind==="reconstructed_table"&&<p className="notice">{t.source_kind==="pdf_words"?"Observed PDF word evidence":t.source_kind==="region_ocr"?"Targeted OCR word evidence":"Observed native text evidence"} · {t.issues?.length?t.issues.join(", "):"Derived candidate; not financial approval"}</p>}
      {t.kind==="source_geometry"&&<p className="notice">Original text items only. Ambiguous items are listed below, never split or calculated.</p>}
      {(t.header.length>0||t.rows.length>0)&&<div className="native-table-scroll"><table className="native-table"><thead>{t.header.length>0&&<tr>{t.header.map((c,j)=>renderCell(t,c,"header",0,j,"th"))}</tr>}</thead><tbody>{t.rows.map((row,i)=>match(row)?<tr key={i}>{row.map((c,j)=>renderCell(t,c,"rows",i,j,"td"))}</tr>:null)}</tbody></table></div>}
      {t.kind==="unresolved_grid"&&<pre className="full-text">{(t.lines||[]).map(l=>typeof l==="string"?l:JSON.stringify(l)).join("\n")||"No structured rows returned."}</pre>}
      {(t.unassigned||[]).map((entry,i)=><div key={i} className="notice"><span>Unassigned source items · row {entry.row_index+1}: </span>{entry.items.map((c,j)=>{const e=asEvidence(t,c,"unassigned",i,j);return <button key={j} className="field-button source-value" onClick={()=>onSelect(e.row,e.role)}>{c.text}</button>})}</div>)}
    </article>)}
  </div>
}
