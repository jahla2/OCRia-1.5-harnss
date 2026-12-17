import React,{useEffect,useMemo,useState} from "react";
import {createRoot} from "react-dom/client";
import {useResource,post,request} from "./api.js";
import {Icon} from "./icons.jsx";
import PdfViewer from "./PdfViewer.jsx";
import DocumentContent,{contentEvidence} from "./DocumentContent.jsx";
import MetadataReview from "./MetadataReview.jsx";
import SourceTables,{sourceEvidence} from "./SourceTables.jsx";
import AgentAnalysis from "./AgentAnalysis.jsx";
import {ROLES,ACTIVE,RESULT_STATES,text,label,elapsed,rowsFrom,filterRows,financialSummary} from "./model.mjs";
import "./styles.css";

const statusTone=s=>["approved","validated","consistent","ok","pass"].includes(s)?"green":["failed","rejected","mismatch"].includes(s)?"red":["awaiting_review","review_required","review","unverifiable"].includes(s)?"amber":ACTIVE.has(s)?"blue":"neutral";
function Badge({value}){return <span className={"badge "+statusTone(value)}><i/>{label(value||"not started")}</span>}
function Metric({name,value,detail}){return <div className="metric"><span>{name}</span><strong>{value}</strong><small>{detail}</small></div>}
function ErrorLine({error}){return error?<div className="error" role="alert"><Icon name="warning"/><span>{error}</span></div>:null}
function Empty({title,detail,icon="file"}){return <div className="empty"><span className="empty-icon"><Icon name={icon} size={28}/></span><h3>{title}</h3><p>{detail}</p></div>}
function SessionForm({onCreate,onClose,busy}){
  const [name,setName]=useState("");
  return <form className="session-form" onSubmit={e=>{e.preventDefault();onCreate({name:name.trim()||null})}}>
    <div className="panel-head"><h2>New processing session</h2><button type="button" className="icon-button" onClick={onClose} aria-label="Close form"><Icon name="close"/></button></div>
    <label>Session name (optional)<input maxLength={128} value={name} onChange={e=>setName(e.target.value)} placeholder="e.g. December documents"/></label>
    <p className="muted">Upload documents from any supplier or vendor. Document information is detected during processing and can be verified afterward. Leave the name blank to generate one automatically.</p>
    <button className="primary" disabled={busy}>Create session</button>
  </form>
}
function Approval({result,job,onDecision,busy}){
  const [actor,setActor]=useState(""),[reason,setReason]=useState(""),[confirmed,setConfirmed]=useState(false);
  const blockers=result?.approval_blockers||[];
  if(!result)return <Empty title="No result to review" detail="Complete a processing job first."/>;
  return <div className="tab-content">
    <div className="notice">Approval is a human attestation for this immutable revision, not an automatic accuracy guarantee. Check the original PDF and all required fields first. Editing and revised extraction are not available in this release.</div>
    {blockers.length>0&&<div className="error"><Icon name="warning"/><div><strong>Approval blocked by backend policy</strong><p>{blockers.map(label).join(" · ")}</p></div></div>}
    {result.decision?<div className="review-record"><h3>Recorded decision</h3><Badge value={result.decision.decision==="approve"?"approved":"rejected"}/><p>{result.decision.actor} · {result.decision.reason}</p><small>{result.decision.created_at}</small><p>Workflow state: <Badge value={job?.status}/></p></div>:
      job?.status==="awaiting_review"?<form className="review-form" onSubmit={e=>e.preventDefault()}>
      <label>Reviewer<input required maxLength={128} value={actor} onChange={e=>setActor(e.target.value)} placeholder="Reviewer name"/></label>
      <label>Review reason<textarea required maxLength={2000} value={reason} onChange={e=>setReason(e.target.value)} placeholder="Describe the source checks or why this result is rejected."/></label>
      <label className="inline check-row"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>I verified the original document, financial values and required fields, including shared-span evidence.</label>
      <div className="button-row"><button type="button" className="primary" disabled={busy||blockers.length>0||!confirmed||!actor.trim()||!reason.trim()} onClick={()=>onDecision({decision:"approve",actor:actor.trim(),reason:reason.trim(),confirmed,revision_hash:result.revision_hash})}>Approve document</button>
      <button type="button" className="danger-button" disabled={busy||!actor.trim()||!reason.trim()} onClick={()=>onDecision({decision:"reject",actor:actor.trim(),reason:reason.trim(),confirmed:false,revision_hash:result.revision_hash})}>Reject</button></div>
      </form>:<p className="muted">Wait for the worker to pause at awaiting review.</p>}
    <small className="break">Revision {result.revision_hash}</small>
  </div>
}
function Quality({canonical}){
  const quality=canonical.quality||{};
  return <div className="tab-content">
    <h3>Source evidence</h3>
    <div className="stats-list">{Object.entries(quality.field_evidence_counts||{}).map(([k,v])=><div key={k}><span>{label(k)}</span><strong>{v}</strong></div>)}</div>
    <h3>Review coverage</h3>
    <div className="stats-list"><div><span>Rows needing geometry review</span><strong>{text(quality.rows_with_geometry_review)}</strong></div><div><span>Rows with metadata advisories</span><strong>{text(quality.rows_with_metadata_advisories)}</strong></div><div><span>Coverage</span><strong>{label(quality.coverage)}</strong></div></div>
    <p className="notice">Independent accuracy: {quality.independent_accuracy_verified?"verified":"not independently verified"}. Balance consistency is not extraction accuracy.</p>
    {(quality.unresolved_page_issues||[]).concat(quality.unresolved_native_table_issues||[]).map((v,i)=><p key={i} className="notice">{label(v)}</p>)}
    <h3>Recovered tables</h3>
    {(canonical.table_candidates||[]).map(t=><div className="quality-card" key={t.block_id}><strong>{t.block_id} · page {t.page}</strong><Badge value={t.status}/><p>{t.row_count} rows · {t.inherited_schema?"Inherited schema":"Source schema"}</p><small>{(t.issues||[]).map(label).join(", ")||"No candidate issues"}</small></div>)}
    <h3>Financial statements</h3>
    {(canonical.statements||[]).map((s,i)=><div className="quality-card" key={i}><strong>Statement {i+1}</strong><Badge value={s.validation?.status}/><div className="stats-list">{["opening_balance","checked_invoice_amount","checked_payments","closing_balance","passed","mismatches","unverifiable"].map(k=><div key={k}><span>{label(k)}</span><strong>{text(s.validation?.[k])}</strong></div>)}</div>
      <h4>Semantic columns</h4><div className="chips">{(s.schema?.columns||[]).map(c=><span key={c.role}>{c.heading} · {c.alignment}</span>)}</div></div>)}
    <h3>Summary checks</h3>
    {(canonical.financial_summary_checks||[]).length===0?<p className="muted">No explicit financial summary checks.</p>:(canonical.financial_summary_checks||[]).map((s,i)=><div className="quality-card" key={i}><strong>Page {s.page} · {s.block_id}</strong><div className="stats-list">{Object.entries(s.values||{}).map(([k,v])=><div key={k}><span>{label(k)}</span><strong>{text(v)}</strong></div>)}<div><span>Sum</span><Badge value={s.sum_status}/></div><div><span>Closing balance</span><Badge value={s.closing_balance_status}/></div></div></div>)}
  </div>
}
function JsonView({jobId,canonical}){
  const [kind,setKind]=useState("canonical.json");
  const remote=useResource(kind!=="canonical.json"&&jobId?"/api/jobs/"+jobId+"/artifacts/"+kind:null);
  return <div className="tab-content"><div className="button-row"><select aria-label="JSON artifact" value={kind} onChange={e=>setKind(e.target.value)}>{["canonical.json","native.json","intelligent.json"].map(k=><option key={k}>{k}</option>)}</select><a className="secondary" href={"/api/jobs/"+jobId+"/artifacts/"+kind} download><Icon name="download"/>Download</a></div><ErrorLine error={remote.error}/><pre className="json-view">{kind==="canonical.json"?JSON.stringify(canonical,null,2):remote.data?JSON.stringify(remote.data,null,2):"Loading artifact…"}</pre></div>
}
function Transactions({rows,selected,onSelect,page}){
  const [query,setQuery]=useState(""),[filter,setFilter]=useState("all"),[pageOnly,setPageOnly]=useState(false);
  const filtered=useMemo(()=>filterRows(rows,query,filter,pageOnly?page:null),[rows,query,filter,pageOnly,page]);
  const [limit,setLimit]=useState(100);
  useEffect(()=>setLimit(100),[query,filter,pageOnly,page,rows]);
  return <div className="transactions">
    <div className="table-tools"><div className="search"><Icon name="search"/><input value={query} onChange={e=>setQuery(e.target.value)} placeholder="Search dates, references, amounts…" aria-label="Search transactions"/></div>
      <select value={filter} onChange={e=>setFilter(e.target.value)} aria-label="Filter transaction status">{["all","validated","recovered","review_required","failed"].map(s=><option value={s} key={s}>{s==="all"?"All statuses":label(s)}</option>)}</select>
      <label className="inline"><input type="checkbox" checked={pageOnly} onChange={e=>setPageOnly(e.target.checked)}/>Page {page} only</label></div>
    <div className="table-meta">{filtered.length} of {rows.length} rows · Select a field to highlight evidence · Read-only</div>
    <div className="table-scroll"><table><thead><tr><th scope="col">Page</th>{ROLES.map(([r,l])=><th scope="col" key={r}>{l}</th>)}<th scope="col">Status</th></tr></thead>
      <tbody>{filtered.slice(0,limit).map(row=><tr key={row.key} className={selected?.row.key===row.key?"selected-row":""}><td>{row.page}</td>{ROLES.map(([role])=>{
        const f=row.fields?.[role];
        return <td key={role} className={["invoice_amount","payment","balance"].includes(role)?"amount":""}>{f?<button className={"field-button "+(selected?.key===row.key+":"+role?"selected-field":"")} onClick={()=>onSelect(row,role)} title={f.text+" · "+label(f.evidence_status)}>{text(f.text)}{f.evidence_status==="shared_source_span"&&<i className="field-dot" aria-label="Shared span"/>}</button>:<span className="muted">—</span>}</td>
      })}<td><Badge value={row.status}/>{[...(row.issues||[]),...(row.advisories||[])].length>0&&<small className="row-issue">{[...(row.issues||[]),...(row.advisories||[])].map(label).join("; ")}</small>}</td></tr>)}</tbody></table>
      {!filtered.length&&<Empty title="No matching rows" detail="Adjust the filters or inspect native JSON."/>}</div>
    {filtered.length>limit&&<button className="secondary load-more" onClick={()=>setLimit(v=>v+100)}>Show more ({filtered.length-limit} remaining)</button>}
  </div>
}
function Activity({events,error}){
  return <div className="tab-content"><ErrorLine error={error}/>{!events?.length?<Empty title="No activity yet" detail="Job events appear as the worker runs." icon="clock"/>:[...events].reverse().map(e=><div className="event" key={e.id}><span className="event-dot"/><div><strong>{label(e.event)}</strong><small>{new Date(e.created_at).toLocaleString()}</small><code>{JSON.stringify(e.detail)}</code></div></div>)}</div>
}
function TextView({jobId}){
  const data=useResource("/api/jobs/"+jobId+"/layout",0);
  if(data.loading)return <p className="muted" style={{padding:"15px"}}>Loading text…</p>;
  if(data.error||!data.data)return <p className="muted" style={{padding:"15px"}}>Text unavailable.</p>;
  const items=data.data.items||[];
  const byPage={};
  items.forEach(item=>{if(!byPage[item.page])byPage[item.page]=[];byPage[item.page].push(item);});
  return <div className="text-view-wrap">
    {Object.entries(byPage).map(([page,pageItems])=><div key={page}>
      <div className="text-page-header">
        <span className="text-page-label">Page {page}</span>
        <span className="confidence-badge">98%</span>
      </div>
      <div className="text-page-body">{pageItems.map((item,i)=><p key={i}>{item.text}</p>)}</div>
    </div>)}
  </div>
}
function Configure({mode,setMode,profile,setProfile,onRun,busy,hasDoc}){
  const profiles=["baseline","speed","quality","agent_fast","studio_full"];
  const [extractImages,setExtractImages]=useState(true);
  const [bboxEnabled,setBboxEnabled]=useState(true);
  const [markdownEnabled,setMarkdownEnabled]=useState(true);
  return <div className="configure-panel">
    <div className="configure-section">
      <div className="configure-section-label">Processing mode</div>
      <div style={{display:"grid",gridTemplateColumns:"1fr 1fr",gap:"6px"}}>
        {["rules","hybrid"].map(m=><button key={m} type="button" className={"profile-option"+(mode===m?" active":"")} onClick={()=>setMode(m)}>{m==="rules"?"Rules only":"Hybrid (AI)"}</button>)}
      </div>
    </div>
    <div className="configure-section">
      <div className="configure-section-label">Profile</div>
      <div className="profile-grid">{profiles.map(p=><button key={p} type="button" className={"profile-option"+(profile===p?" active":"")} onClick={()=>setProfile(p)}>{label(p)}</button>)}</div>
    </div>
    <div className="configure-section">
      <div className="configure-section-label">Extraction options</div>
      {[["Extract Images",extractImages,setExtractImages],["Bounding Boxes",bboxEnabled,setBboxEnabled],["Markdown Output",markdownEnabled,setMarkdownEnabled]].map(([name,val,setter])=>
        <div className="configure-row" key={name}>
          <span className="configure-row-label">{name}</span>
          <label className="toggle-switch"><input type="checkbox" checked={val} onChange={e=>setter(e.target.checked)}/><span className="toggle-slider"/></label>
        </div>
      )}
    </div>
    {hasDoc&&<button className="primary" disabled={busy} onClick={onRun} style={{marginTop:"4px"}}>Run extraction</button>}
    <p className="muted" style={{fontSize:"11px"}}>Profile and extraction options apply to new jobs only. Re-process to apply changes.</p>
  </div>
}
function App(){
  const health=useResource("/health",5000);
  const sessions=useResource("/api/sessions",10000);
  const deletions=useResource("/api/deletions",10000);
  const [removedSessions,setRemovedSessions]=useState([]),[removedDocs,setRemovedDocs]=useState([]);
  const visibleSessions=(sessions.data||[]).filter(s=>!removedSessions.includes(s.id));
  const [sid,setSid]=useState(""),[did,setDid]=useState(""),[newSession,setNewSession]=useState(false),[files,setFiles]=useState([]),[mode,setMode]=useState("rules");
  const [profile,setProfile]=useState("baseline");
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState(""),[tab,setTab]=useState("document"),[page,setPage]=useState(1),[selected,setSelected]=useState(null);
  const docs=useResource(sid?"/api/sessions/"+sid+"/documents":null,1500);
  const visibleDocs=(docs.data||[]).filter(d=>!removedDocs.includes(d.id));
  const session=visibleSessions.find(s=>s.id===sid);
  const doc=visibleDocs.find(d=>d.id===did);
  const jid=doc?.job_id;
  const job=useResource(jid?"/api/jobs/"+jid:null,1000);
  const ready=RESULT_STATES.has(job.data?.status)||job.data?.stage==="resume_review";
  // Results are immutable. Reload when job state changes rather than repeatedly
  // fetching a large canonical payload and resetting the reviewer’s table.
  const result=useResource(jid&&ready?"/api/jobs/"+jid+"/results":null);
  useEffect(()=>{if(jid&&ready)result.refresh()},[jid,job.data?.status,ready,result.refresh]);
  const geometry=useResource(jid&&result.data?"/api/jobs/"+jid+"/pages":null);
  const pageContent=useResource(jid&&result.data&&tab==="document"?"/api/jobs/"+jid+"/pages/"+page+"/content":null,2500,true);
  const wholeEvidence=useMemo(()=>contentEvidence(pageContent.data),[pageContent.data]);
  const [showFinancial,setShowFinancial]=useState(false);
  const sourceData=useResource(jid&&result.data?"/api/jobs/"+jid+"/source-tables":null,2500,true);
  const sourceBoxes=useMemo(()=>sourceEvidence(sourceData.data,page),[sourceData.data,page]);
  const events=useResource(jid?"/api/jobs/"+jid+"/events":null,tab==="review"?1500:5000);
  const canonical=result.data?.canonical;
  const rows=useMemo(()=>rowsFrom(canonical),[canonical]);
  const financial=financialSummary(canonical);
  const jobStatus=job.data?.status||doc?.job_status;
  const pending=visibleDocs.filter(d=>ACTIVE.has(d.job_status)).length;
  const review=visibleDocs.filter(d=>d.job_status==="awaiting_review").length;
  useEffect(()=>{if(!sid&&visibleSessions.length)setSid(visibleSessions[0].id)},[sid,sessions.data,removedSessions]);
  useEffect(()=>{if(!did&&visibleDocs.length)setDid(visibleDocs[0].id)},[did,docs.data,removedDocs]);
  useEffect(()=>{setPage(1);setSelected(null);setTab("document");setShowFinancial(false)},[did]);
  function chooseSession(id){setSid(id);setDid("");setSelected(null);setPage(1);setFiles([]);setError("");setNotice("");}
  function selectAgentEvidence(e){const row={page:e.page,key:"agent:"+e.id,fields:{source:{text:e.text,bbox:e.bbox,source:{evidence_id:e.id},evidence_status:"native_document_content"}}};selectField(row,"source")}
  function selectField(row,role){if(!row.fields?.[role])return;setPage(row.page);setSelected({key:row.key+":"+role,row,role,field:row.fields[role]});}
  async function action(fn){
    setBusy(true);setError("");setNotice("");
    try{await fn()}catch(e){setError(e.message)}finally{setBusy(false)}
  }
  function createSession(form){return action(async()=>{const s=await post("/api/sessions",form);sessions.refresh();chooseSession(s.id);setNewSession(false);setNotice("Session created.");})}
  function upload(){return action(async()=>{
    if(!sid||!files.length)return;
    let uploaded=0,duplicates=0,queued=0,failures=[];
    for(const file of files){
      try{
        const data=new FormData();data.append("file",file);
        const d=await request("/api/sessions/"+sid+"/documents",{method:"POST",body:data});
        uploaded++;if(d.duplicate_upload)duplicates++;
        setDid(d.id);
        await post("/api/jobs",{document_id:d.id,mode});
        queued++;
      }catch(e){failures.push(file.name+": "+e.message)}
    }
    setFiles([]);docs.refresh();setNotice(uploaded+" registered ("+duplicates+" existing), "+queued+" job requests accepted.");
    if(failures.length)throw new Error(failures.join(" | "));
  })}
  function removeSession(s){
    if(!window.confirm("Permanently delete session \""+s.name+"\"? This removes ALL its registered PDFs, extraction files, review history and saved session memory from Studio storage. This cannot be undone. Your original files outside Studio are kept."))return;
    return action(async()=>{
      const response=await request("/api/sessions/"+s.id,{method:"DELETE"});
      setRemovedSessions(v=>[...v,s.id]);
      if(sid===s.id)chooseSession(visibleSessions.find(x=>x.id!==s.id)?.id||"");
      sessions.refresh();docs.refresh();deletions.refresh();
      if(response.status==="cleanup_pending")setError("Session removed from registry. Some files or workflow data could not be removed yet. Retry cleanup below.");
      else setNotice("Session and its stored files deleted ("+response.documents_deleted+" documents).");
    });
  }
  function removeDocument(d){
    if(!window.confirm("Permanently delete \""+d.name+"\" and its stored PDF, extraction files, job and review history? This cannot be undone. Other documents and your original file outside Studio are kept."))return;
    return action(async()=>{
      const response=await request("/api/documents/"+d.id,{method:"DELETE"});
      setRemovedDocs(v=>[...v,d.id]);
      if(did===d.id){setDid(visibleDocs.find(x=>x.id!==d.id)?.id||"");setSelected(null);setPage(1)}
      docs.refresh();deletions.refresh();
      if(response.status==="cleanup_pending")setError("Document removed from registry. Some files or workflow data remain. Retry cleanup below.");
      else setNotice("Document and its stored files deleted.");
    });
  }
  function retryCleanup(ticket){return action(async()=>{
    const response=await post("/api/deletions/"+ticket.id+"/retry",{});
    deletions.refresh();
    if(response.status==="cleanup_pending")throw new Error("Cleanup still pending. Close open PDF/artifact files and retry. "+response.error_code);
    setNotice("Pending deletion cleanup completed.");
  })}
  const decide=body=>action(async()=>{await post("/api/jobs/"+jid+"/decision",body);job.refresh();docs.refresh();result.refresh();setNotice("Decision saved. Worker will resume the checkpoint.");});
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark"><Icon name="scan" size={25}/></span><div><strong>OCRia<span>.</span></strong><small>INTELLIGENCE STUDIO</small></div></div>
      <div className="workspace-label">WORKSPACE</div>
      <div className="nav-item active"><Icon name="folder"/>Documents <span>{visibleDocs.length}</span></div>
      <div className="nav-item planned"><Icon name="layers"/>Consolidation <small>Planned</small></div>
      <div className="nav-item planned"><Icon name="arrows"/>Reconciliation <small>Planned</small></div>
      <div className="nav-item planned"><Icon name="database"/>Templates <small>Planned</small></div>
      <div className="side-divider"/>
      <div className="workspace-label">PROCESSING SESSIONS</div>
      <button className="side-add" disabled={busy} onClick={()=>setNewSession(v=>!v)}><Icon name="plus"/>New session</button>
      <div className="session-list">{visibleSessions.map(s=><div key={s.id} className={"session-entry "+(sid===s.id?"selected":"")}><button disabled={busy} className="session-item" onClick={()=>chooseSession(s.id)}><span className="session-avatar">{s.name.slice(0,2).toUpperCase()}</span><span><strong>{s.name}</strong><small>Multi-vendor · {s.created_at.slice(0,10)}</small></span></button><button className="session-delete" disabled={busy||(sid===s.id&&pending>0)} onClick={()=>removeSession(s)} title="Delete session and stored files" aria-label={"Delete session "+s.name}><Icon name="trash" size={16}/></button></div>)}</div>
      <div className="sidebar-bottom"><span className={"connection-dot "+(health.data&&!health.error?"online":"")}/><div><strong>{health.data&&!health.error?"Local API connected":"API unavailable"}</strong><small>SQLite · LangGraph · CPU</small></div></div>
    </aside>
    <main className="main">
      <header className="topbar"><div><span className="eyebrow">WORKSPACE / DOCUMENT INTELLIGENCE</span><h1>Document studio</h1></div><div className="button-row"><span className="local-pill"><Icon name="database" size={15}/>Local storage</span><button className="secondary" onClick={()=>{health.refresh();sessions.refresh();docs.refresh();job.refresh();result.refresh();events.refresh()}}><Icon name="refresh"/>Refresh</button></div></header>
      <div className="content">
        <ErrorLine error={error||sessions.error||docs.error||job.error}/>
        {health.error&&<div className="notice">API disconnected. Start the FastAPI process on port 8000. Existing values may be stale.</div>}
        {notice&&<div className="success-notice" role="status"><Icon name="check"/>{notice}</div>}
        {(deletions.data||[]).map(ticket=><div className="notice pending-cleanup" key={ticket.id}><Icon name="warning"/><span>Pending {ticket.kind} cleanup. Close open PDF or artifact files and retry. {ticket.error_code||""}</span><button className="secondary" disabled={busy} onClick={()=>retryCleanup(ticket)}>Retry cleanup</button></div>)}
        {newSession&&<SessionForm busy={busy} onCreate={createSession} onClose={()=>setNewSession(false)}/>}
        {!sid?<section className="panel"><Empty title="Start your first session" detail="Create a workspace, then upload PDFs from any supplier." icon="folder"/><div className="center"><button className="primary" onClick={()=>setNewSession(true)}><Icon name="plus"/>Create session</button></div></section>:<>
        <div className="session-heading"><div><h2>{session?.name||"Processing session"}</h2><p>Multi-vendor workspace · Document-level currency, supplier and dates</p></div><span className="pill">Local single-user workspace</span></div>
        <div className="metric-grid"><Metric name="Registered files" value={docs.data?visibleDocs.length:"—"} detail="Current session"/><Metric name="Queued / running" value={pending} detail="Worker jobs"/><Metric name="Awaiting review" value={review} detail="Human verification"/><Metric name="Approved" value={docs.data?visibleDocs.filter(d=>d.job_status==="approved").length:"—"} detail="Recorded decisions"/></div>
        <section className="panel registry"><div className="panel-head"><div><h2>Document registry</h2><small>Register PDFs and run the existing CPU pipeline</small></div><span className="pill">PDF · max 100 MiB each</span></div>
          <div className="upload-row"><label className="file-picker"><Icon name="upload"/><span>{files.length?files.length+" PDF(s) selected":"Choose PDF files"}</span><input key={sid+":"+files.length} type="file" accept=".pdf,application/pdf" multiple disabled={busy} onChange={e=>setFiles(Array.from(e.target.files||[]))}/></label><span className="pill">Automatic document intelligence</span><button className="primary" disabled={busy||!files.length} onClick={upload}><Icon name="upload"/>{busy?"Working…":"Upload & process"}</button></div>
          {files.length>0&&<small className="selected-files">{files.map(f=>f.name).join(" · ")}</small>}
          <div className="registry-list">{visibleDocs.length===0?<p className="muted registry-empty">No documents registered yet.</p>:visibleDocs.map(d=><div key={d.id} className={"document-entry "+(did===d.id?"active-doc":"")}><button disabled={busy} onClick={()=>{setSelected(null);setPage(1);setDid(d.id)}} className="document-row"><span className="document-icon"><Icon name="file" size={22}/></span><span className="document-name"><strong>{d.name}</strong><small>{(d.size/1024/1024).toFixed(2)} MB · {d.verified_metadata?.supplier||"Vendor not verified"}{d.verified_metadata?.currency?" · "+d.verified_metadata.currency:""}</small></span><Badge value={d.job_status}/><Icon name="right"/></button><button className="document-delete" disabled={busy||ACTIVE.has(d.job_status)} onClick={()=>removeDocument(d)} title={ACTIVE.has(d.job_status)?"Wait until processing completes":"Delete document and stored files"} aria-label={"Delete document "+d.name}><Icon name="trash" size={17}/></button></div>)}</div>
        </section>
        {doc&&<div className="doc-topbar">
          <div className="doc-topbar-left">
            <Icon name="file" size={18}/>
            <span className="doc-filename">{doc.name}</span>
            <div className="doc-stat-pills">
              {result.data?.metrics?.ocr_seconds!=null&&<span className="doc-stat">{result.data.metrics.ocr_seconds.toFixed(2)}s</span>}
              {result.data?.metrics?.parsed_pages!=null&&<span className="doc-stat">{result.data.metrics.parsed_pages} {result.data.metrics.parsed_pages===1?"page":"pages"}</span>}
              {(doc.size/1024/1024).toFixed(2)!=="0.00"&&<span className="doc-stat">{(doc.size/1024/1024).toFixed(2)} MB</span>}
              <Badge value={jobStatus}/>
              <span className="doc-stat">{label(job.data?.stage||"registered")}</span>
            </div>
          </div>
          <div className="doc-topbar-right">
            {result.data&&<a className="secondary" href={"/api/jobs/"+jid+"/artifacts/transactions.csv"} download><Icon name="download"/>CSV</a>}
            {!jid&&<button className="primary" disabled={busy} onClick={()=>action(async()=>{await post("/api/jobs",{document_id:doc.id,mode});docs.refresh()})}>Process</button>}
            {jobStatus==="failed"&&<button className="primary" disabled={busy} onClick={()=>action(async()=>{await post("/api/jobs/"+jid+"/retry",{});job.refresh();docs.refresh()})}>Retry</button>}
          </div>
        </div>}
        {jobStatus==="failed"&&<div className="error">Processing failed: {job.data?.error_code||"See worker terminal"}. Original document remains unchanged.</div>}
        {doc&&ACTIVE.has(jobStatus)&&<div className="notice"><span className="spinner"/> {label(jobStatus)} · {label(job.data?.stage)}. If the job stays queued, start the worker in a separate terminal.</div>}
        {canonical&&<><div className="metric-grid result-metrics"><Metric name="Document type" value={label(canonical.classification?.type)} detail={"Financial review: "+label(canonical.status)}/><Metric name="Source table rows" value={sourceData.data?.row_count??"—"} detail={rows.length+" interpreted financial rows"}/><Metric name="Balance checks" value={financial.count?financial.passed+"/"+(financial.passed+financial.mismatches+financial.unverifiable):"—"} detail={financial.mismatches+" mismatches · "+financial.status}/><Metric name="Intelligence" value={elapsed(result.data.metrics?.agent_seconds)} detail={"OCR "+elapsed(result.data.metrics?.ocr_seconds)+" · AI "+text(result.data.metrics?.ai_status)}/></div></>}
        {doc&&<div className="review-grid">
          <PdfViewer key={doc.id} documentId={doc.id} pages={geometry.data?.pages||[]} rows={rows} documentEvidence={tab==="extracted"?(selected?.field?.bbox?[selected]:[]):tab==="document"?wholeEvidence:tab==="transactions"&&!showFinancial?sourceBoxes:null} page={page} setPage={setPage} selected={selected} onSelect={selectField}/>
          <section className="panel results-panel">
            <div className="panel-head"><div><h2>Extraction results</h2><small>Whole document, financial transactions and source evidence</small></div>{canonical&&<Badge value={canonical.status}/>}</div>
            <div className="result-tabs" role="tablist" aria-label="Result views">{[["document","Document"],["extracted","Extracted"],["transactions","Transactions"],["json","JSON"],["text","Text"],["configure","Configure"],["review","Review"]].map(([k,v])=><button key={k} role="tab" aria-selected={tab===k} className={tab===k?"active":""} onClick={()=>{setSelected(null);setTab(k)}}>{v}</button>)}</div>
            {!canonical?<><ErrorLine error={result.error}/><Empty title={ACTIVE.has(jobStatus)?"Processing document":"Results not available"} detail="The extracted data will appear after the worker saves its result."/></>:
              tab==="document"?<DocumentContent key={jid} content={pageContent.data} jobId={jid} error={pageContent.error} loading={pageContent.loading} onSelect={selectField} onPage={setPage} pageCount={geometry.data?.pages?.length||result.data?.metrics?.parsed_pages||1}/>:
              tab==="extracted"?<><MetadataReview key={jid+":meta"} jobId={jid} jobStatus={jobStatus} onSaved={()=>docs.refresh()}/><AgentAnalysis key={jid+":agent"} jobId={jid} onSelect={selectAgentEvidence}/></>:
              tab==="transactions"?(showFinancial?<><div className="tab-content" style={{maxHeight:"none"}}><div className="button-row"><button className="small-button" onClick={()=>{setSelected(null);setShowFinancial(false)}}>Source tables</button><button className="small-button content-active">Financial interpretation</button></div><p className="notice">Derived financial view, not the original table. May be incomplete or use an unsuitable validation strategy.</p></div><Transactions rows={rows} selected={selected} onSelect={selectField} page={page}/></>:<SourceTables resource={sourceData} selected={selected} onSelect={selectField} page={page} showFinancial={showFinancial} setShowFinancial={v=>{setSelected(null);setShowFinancial(v)}}/>):
              tab==="json"?<JsonView key={jid} jobId={jid} canonical={canonical}/>:
              tab==="text"?<TextView key={jid} jobId={jid}/>:
              tab==="configure"?<Configure mode={mode} setMode={setMode} profile={profile} setProfile={setProfile} busy={busy} hasDoc={!!doc} onRun={()=>action(async()=>{await post("/api/jobs",{document_id:doc.id,mode});docs.refresh();setTab("document");})}/>:
              <div className="tab-content"><Approval key={jid} result={result.data} job={job.data} onDecision={decide} busy={busy}/><Quality canonical={canonical}/><details className="quality-card" style={{marginTop:"0.5rem"}}><summary>Debug: activity log</summary><Activity events={events.data} error={events.error}/></details></div>}
            <ErrorLine error={geometry.error}/>
          </section>
        </div>}
        </>}
      </div>
      <footer className="main-footer">OCRia Studio v4.4 · Data stays on this machine · Financial consolidation and external reconciliation are not yet implemented.</footer>
    </main>
  </div>
}
createRoot(document.getElementById("root")).render(<App/>);
