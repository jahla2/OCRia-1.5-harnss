import React,{useState} from "react";
import {useResource} from "./api.js";
function label(s){return String(s??"unknown").replaceAll("_"," ")}
function EvidenceButton({item,onSelect}){
  if(!item)return null;
  return <button type="button" className="agent-evidence" onClick={()=>onSelect(item)}><span>{item.text||item.kind}</span><small>Page {item.page} · {item.id}{item.bbox?" · locate source":" · no precise box"}{item.truncated?" · excerpt":""}</small></button>
}
function Trace({items,onSelect}){
  function refs(value,out=[]){
    if(!value||typeof value!=="object"||out.length>=12)return out;
    if(typeof value.id==="string"&&typeof value.text==="string"&&Number.isInteger(value.page)){out.push(value);return out;}
    for(const child of Object.values(value))refs(child,out);
    return out;
  }
  return <div className="agent-trace">{items.map((t,i)=><details key={i} className="quality-card"><summary>{i+1}. {t.tool} · {t.origin} · {label(t.status)} · {t.elapsed_ms} ms</summary>{t.arguments&&<pre className="full-text">{JSON.stringify(t.arguments,null,2)}</pre>}{t.error_code&&<p className="notice">{t.error_code}</p>}{refs(t.observation).map((e,j)=><EvidenceButton key={j} item={e} onSelect={onSelect}/>)}{t.observation!=null&&<details><summary>Tool observation (JSON)</summary><pre className="full-text">{JSON.stringify(t.observation,null,2)}</pre></details>}</details>)}</div>
}
function Report({record,onSelect}){
  const a=record?.analysis;
  if(!a)return null;
  const o=a.overview||{};
  const success=(a.trace||[]).some(t=>t.tool==="ollama_chat"&&t.status==="ok");
  return <div className="agent-report">
    <div className="agent-kpis"><div><small>Analysis type</small><strong>{label(o.document_type)}</strong></div><div><small>Evidence items</small><strong>{o.evidence_count??"—"}</strong></div><div><small>Analysis time</small><strong>{a.elapsed_ms} ms</strong></div></div>
    <p className="muted">{o.pages} pages · {o.table_count} tables · {o.images} image references · {a.model_rounds} model rounds · {a.model_tool_calls} model tool calls</p>
    <div className="quality-card"><strong>Automatic extraction · {label(a.model_status)}</strong><small>{success?"Local model responded. Inspect tool trace for accepted calls.":"No successful model request recorded."} Original evidence is preserved.</small></div>
    {["timeout","unavailable","http_error","invalid_response","budget_reached","model_busy","no_grounded_selection"].includes(a.model_status)&&<p className="notice">Automatic model enrichment was incomplete. Deterministic extraction remains available; unresolved fields require review.</p>}
    <h3>Schema and extraction candidates</h3>
    <div className="chips">{(o.schema_fields||[]).map(f=><span key={f}>{label(f)}</span>)}</div>
    {Object.entries(o.candidates||{}).map(([field,values])=><div className="quality-card" key={field}><h4>{label(field)}</h4>{values.map((c,i)=><div key={i}><strong>{c.candidate}</strong><small> · {label(c.rule)} · suggested</small>{(c.evidence||[]).map(e=><EvidenceButton key={e.id} item={e} onSelect={onSelect}/>)}</div>)}</div>)}
    {(o.fields_without_unique_candidate||[]).length>0&&<p className="notice">Missing or ambiguous candidates: {o.fields_without_unique_candidate.map(label).join(", ")}.</p>}
    <h3>Accepted automatic model suggestions</h3>
    {a.improvements?.added_model_candidates?.length?a.improvements.added_model_candidates.map((s,i)=><div className="quality-card" key={i}><small>{label(s.field)} · unverified suggestion</small><strong>{s.candidate.value}</strong>{s.candidate.evidence.map(e=><EvidenceButton key={e.id} item={e} onSelect={onSelect}/>)}</div>):<p className="muted">No additional accepted model suggestions. Existing source candidates are retained.</p>}
    <p className="muted">Model: {a.model||"rules only"} · Context: {a.runtime_options?.num_ctx??"—"} · GPU: {a.runtime_options?.num_gpu===undefined?"automatic":a.runtime_options.num_gpu}</p>
    <h3>Spatial reconstruction</h3>
    <p className="muted">{a.improvements?.table_regions?.length||0} detected or unresolved table regions</p>
    {(a.improvements?.table_regions||[]).filter(r=>r.kind!=="detected_table").map(r=><div className="quality-card" key={r.id}><strong>{label(r.kind)}</strong><small>Page {r.page} · {r.id}</small><EvidenceButton item={{id:r.id,page:r.page,text:"Locate unresolved region",bbox:r.bbox}} onSelect={onSelect}/></div>)}
    <p className="muted">{a.improvements?.reconstructed_tables?.length||0} derived table candidates · {a.selected_tables?.length||0} model-selected candidates · {a.improvements?.logo_candidates?.length||0} header graphic candidates</p>
    {(a.improvements?.reconstructed_tables||[]).map(t=><div className="quality-card" key={t.id}><strong>{label(t.role)}</strong><small>{t.rows.length} rows · {label(t.source_kind)} · {t.issues.length?t.issues.map(label).join(", "):"No structural issues recorded; review required"}</small>{t.header.map((c,i)=>c.bbox&&<EvidenceButton key={i} item={{id:t.id+":header:"+i,page:t.page,text:c.text,bbox:c.bbox}} onSelect={onSelect}/>)}</div>)}
    {(a.improvements?.spatial_diagnostics||[]).map((d,i)=><div className="quality-card" key={"spatial-diagnostic-"+i}><small>{d.page?"Page "+d.page+" · ":""}{label(d.stage)} · {label(d.status)}{d.error_code?" · "+d.error_code:""}</small></div>)}
    <h3>Table understanding</h3>{(a.improvements?.table_roles||[]).map(t=><div className="quality-card" key={t.table_id}><strong>{label(t.role)}</strong><small>{t.table_id} · suggested</small>{t.headings.map(e=><EvidenceButton key={e.id} item={e} onSelect={onSelect}/>)}</div>)}
    <h3>Source tables</h3>
    {(a.tables||[]).map(t=><details className="quality-card" key={t.id}><summary>{t.id} · page {t.page} · {t.rows} rows</summary>{t.headings.map(e=><EvidenceButton item={e} key={e.id} onSelect={onSelect}/>)}<small>{t.issues.join(", ")}</small></details>)}
    <h3>Advisory financial checks</h3>
    {(a.financial_checks||[]).length?(a.financial_checks||[]).map((f,i)=><div className="quality-card" key={i}><strong>{label(f.subtype)} · {f.passed}/{f.checked} checks</strong><small>Calculated sum of displayed balances: {f.calculated_sum}. Not an OCR value or approval decision.</small>{f.printed_total_evidence.map(e=><EvidenceButton item={e} key={e.id} onSelect={onSelect}/>)}</div>):<p className="muted">No eligible complete outstanding-invoice table. Existing financial interpretation is unchanged.</p>}
    <details className="quality-card" style={{marginTop:"1rem"}}><summary>Debug: agent execution trace ({(a.trace||[]).length} steps · {a.model_rounds} rounds · {a.model_tool_calls} tool calls)</summary><Trace items={a.trace||[]} onSelect={onSelect}/><details style={{marginTop:"0.5rem"}}><summary>Saved analysis JSON</summary><pre className="full-text">{JSON.stringify(a,null,2)}</pre></details></details>
  </div>
}
function LayoutView({jobId,onSelect}){
  const data=useResource("/api/jobs/"+jobId+"/layout",0);
  const [page,setPage]=useState(1);
  const [showJson,setShowJson]=useState(false);
  if(data.loading)return <p className="muted">Loading layout…</p>;
  if(data.error||!data.data)return <p className="muted">Layout unavailable.</p>;
  const pages=data.data.pages||[];
  const items=(data.data.items||[]).filter(x=>x.page===page);
  function download(){
    const blob=new Blob([JSON.stringify(data.data,null,2)],{type:"application/json"});
    const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="layout.json";a.click();
  }
  return <div>
    <div style={{display:"flex",gap:"0.5rem",alignItems:"center",marginBottom:"0.5rem"}}>
      <strong>Reading-order items · {data.data.items?.length} total</strong>
      <select value={page} onChange={e=>setPage(Number(e.target.value))} style={{marginLeft:"auto"}}>
        {pages.map(p=><option key={p.page} value={p.page}>Page {p.page} ({p.width?.toFixed(0)}×{p.height?.toFixed(0)} pt)</option>)}
      </select>
      <button type="button" onClick={download}>Download JSON</button>
      <button type="button" onClick={()=>setShowJson(s=>!s)}>{showJson?"Hide":"Show"} raw JSON</button>
    </div>
    {showJson&&<pre className="full-text" style={{maxHeight:"300px",overflow:"auto"}}>{JSON.stringify(data.data,null,2)}</pre>}
    <table style={{width:"100%",fontSize:"0.78rem",borderCollapse:"collapse"}}>
      <thead><tr style={{textAlign:"left",borderBottom:"1px solid #ccc"}}>
        <th style={{padding:"2px 6px"}}>ID</th>
        <th style={{padding:"2px 6px"}}>Text</th>
        <th style={{padding:"2px 6px"}}>BBox [x1,y1,x2,y2]</th>
        <th style={{padding:"2px 6px"}}>Locate</th>
      </tr></thead>
      <tbody>{items.map(item=><tr key={item.id} style={{borderBottom:"1px solid #eee"}}>
        <td style={{padding:"2px 6px",fontFamily:"monospace",whiteSpace:"nowrap"}}>{item.id}</td>
        <td style={{padding:"2px 6px"}}>{item.text}</td>
        <td style={{padding:"2px 6px",fontFamily:"monospace",whiteSpace:"nowrap"}}>{item.bbox?item.bbox.map(v=>v?.toFixed(1)).join(", "):"—"}</td>
        <td style={{padding:"2px 6px"}}>{item.bbox&&<button type="button" className="agent-evidence" onClick={()=>onSelect(item)} style={{padding:"1px 6px"}}>↗</button>}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

export default function AgentAnalysis({jobId,onSelect}){
  const data=useResource("/api/jobs/"+jobId+"/agent-analysis",2500);
  const health=useResource("/api/agent/health",10000);
  return <div className="tab-content agent-analysis">
    <h3>Automatic document intelligence</h3>
    <div className="quality-card"><strong>{label(health.data?.provider||"ollama")} · {label(health.data?.status||"checking")}</strong>
      <small>{health.data?.model||"—"} · {health.data?.model_installed===true?"model ready":health.data?.model_installed===false?"not installed":"installation unverified"} · {health.data?.provider&&health.data.provider!=="ollama"?"cloud inference":"GPU "+( health.data?.gpu_mode||"unknown")}</small>
      {health.data?.loaded_models?.length>0&&<small>Loaded: {health.data.loaded_models.map(m=>m.name||m.model).join(", ")}</small>}
      {health.error&&<small>{health.error}</small>}</div>
    <p className="notice">Runs automatically after OCR. The agent inspects native evidence, selects tools for unresolved fields and saves suggested improvements. No user prompt or analysis button is required.</p>
    {data.error&&<p className="error">{data.error}</p>}
    {!data.data?.automatic&&!data.error&&<p className="muted">Waiting for the processing worker to complete automatic enrichment. Older documents are analyzed from saved OCR evidence when the worker is idle.</p>}
    <Report record={data.data?.automatic} onSelect={onSelect}/>
    <h3>OCR layout · raw text with bounding boxes</h3>
    <p className="muted">All text items from the OCR artifact in reading order. Each item has its source bounding box in PDF points (top-left origin).</p>
    <LayoutView jobId={jobId} onSelect={onSelect}/>
  </div>
}
