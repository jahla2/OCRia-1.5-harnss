import React,{useEffect,useState} from "react";
import {useResource,request} from "./api.js";
const fields=[["supplier","Supplier / vendor"],["customer","Customer / legal entity"],["currency","Currency"],["document_date","Document date"],["period_start","Period start"],["period_end","Period end"]];
export default function MetadataReview({jobId,jobStatus,onSaved}){
  const resource=useResource("/api/jobs/"+jobId+"/metadata");
  const record=resource.data;
  const [values,setValues]=useState({}),[actor,setActor]=useState(""),[confirmed,setConfirmed]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  useEffect(()=>{if(record){
    const suggested=Object.fromEntries(fields.flatMap(([k])=>{const c=record.candidates?.fields?.[k]||[];return c.length===1?[[k,c[0].value]]:[]}));
    setValues(record.version>0?record.verified||{}:suggested);setConfirmed(false)
  }},[record]);
  const canEdit=["awaiting_review","approved"].includes(jobStatus);
  async function save(e){
    e.preventDefault();setBusy(true);setError("");setNotice("");
    try{
      const body=Object.fromEntries(fields.map(([k])=>[k,values[k]?.trim()||null]));
      await request("/api/jobs/"+jobId+"/metadata",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({...body,revision_hash:record.revision_hash,version:record.version,actor:actor.trim(),confirmed})});
      resource.refresh();onSaved();setNotice("Verified document information saved.");
    }catch(e){setError(e.message)}finally{setBusy(false)}
  }
  if(resource.error)return <div className="tab-content"><p className="error">{resource.error}</p><button className="secondary" onClick={resource.refresh}>Retry</button></div>;
  if(!record)return <div className="tab-content">Loading document information…</div>;
  const candidates=record.candidates?.fields||{},observed=record.candidates?.observed_transaction_dates;
  const status=record.version>0?"Verified values saved":"Not verified";
  return <form className="tab-content metadata-review" onSubmit={save}>
    <h3>Document information · {status}</h3>
    {!record.automatic_analysis_ready&&<p className="notice">Automatic enrichment is pending. Reopen this tab after the worker completes it.</p>}
    {record.automatic_analysis_ready&&<small>Includes automatic extraction suggestions; review before saving.</small>}
    <p className="notice">Unique suggestions are prefilled for convenience, not verified. Select or correct values after checking the original document. Leave unknown fields blank; no session-level defaults are applied.</p>
    <small>Detected document type: {record.candidates?.document_type||"unknown"}{record.verified_by?" · Last reviewed by "+record.verified_by:""}</small>
    {observed&&<p className="muted">Observed transaction dates: {observed.earliest} to {observed.latest}. These are not necessarily the accounting period.</p>}
    <div className="stats-list">{fields.map(([key,title])=><div key={key}><span>{title}</span><strong>{record.verified?.[key]||((candidates[key]||[]).length===1?candidates[key][0].value+" · suggested":"Not identified")}</strong></div>)}</div>
    {fields.map(([key,title])=><div className="metadata-field" key={key}>
      <label>{title}<input disabled={busy||!canEdit} value={values[key]||""} type={["document_date","period_start","period_end"].includes(key)?"date":"text"} pattern={key==="currency"?"[A-Z]{3}":undefined} maxLength={key==="currency"?3:180} onChange={e=>{setValues(v=>({...v,[key]:key==="currency"?e.target.value.toUpperCase():e.target.value}));setConfirmed(false)}}/></label>
      {(candidates[key]||[]).length===0?<small>No explicit candidate detected.</small>:(candidates[key]||[]).map((c,i)=><button type="button" className="metadata-candidate" key={i} disabled={busy||!canEdit} onClick={()=>{setValues(v=>({...v,[key]:c.value}));setConfirmed(false)}}><strong>Use {c.value}</strong><small>Page {c.page} · {c.quote}</small></button>)}
    </div>)}
    {(candidates.unassigned_parties||[]).length>0&&<div className="quality-card"><h3>Other detected company names</h3><small>Roles are unknown. Assign only after checking the source.</small>{candidates.unassigned_parties.map((c,i)=><div key={i}><strong>{c.value}</strong><small> · Page {c.page}</small><div className="button-row"><button className="small-button" type="button" disabled={busy||!canEdit} onClick={()=>{setValues(v=>({...v,supplier:c.value}));setConfirmed(false)}}>Use as vendor</button><button type="button" className="small-button" disabled={busy||!canEdit} onClick={()=>{setValues(v=>({...v,customer:c.value}));setConfirmed(false)}}>Use as customer</button></div></div>)}</div>}
    {Object.entries(candidates).filter(([key])=>!fields.some(([k])=>k===key)&&key!=="unassigned_parties").map(([key,values])=><div className="quality-card" key={key}><strong>{key.replaceAll("_"," ")}</strong>{values.map((c,i)=><div key={i}><strong>{c.value}</strong><small> · page {c.page} · {c.rule.replaceAll("_"," ")} · unverified</small><p className="muted">{c.quote}</p></div>)}</div>)}
    <label>Reviewer<input value={actor} maxLength={128} disabled={!canEdit||busy} onChange={e=>setActor(e.target.value)} required/></label>
    <label className="inline check-row"><input type="checkbox" checked={confirmed} disabled={!canEdit||busy} onChange={e=>setConfirmed(e.target.checked)}/>I verified these values against the source PDF.</label>
    {error&&<p className="error" role="alert">{error}</p>}{notice&&<p className="success-notice">{notice}</p>}
    <button className="primary" disabled={!canEdit||busy||!confirmed||!actor.trim()}>Save verified information</button>
    <small>This records document metadata independently of the financial approval. Blank fields remain unverified.</small>
  </form>
}
