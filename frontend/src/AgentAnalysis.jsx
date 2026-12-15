import React,{useEffect,useState} from "react";
import {useResource,post} from "./api.js";
const defaults=["Identify the supplier, customer, statement date and currency. Select exact evidence for each field.","Find the outstanding balance and inspect the relevant source table.","Explain which table is the main transaction table and identify its printed column headings using evidence.","Find invoice number and total using exact source evidence."];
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
  return <div className="agent-report">
    <div className="agent-kpis"><div><small>Analysis type</small><strong>{label(o.document_type)}</strong></div><div><small>Evidence items</small><strong>{o.evidence_count??"—"}</strong></div><div><small>Analysis time</small><strong>{a.elapsed_ms} ms</strong></div></div>
    <p className="muted">{o.pages} pages · {o.table_count} tables · {o.images} image references · {a.model_rounds} model rounds · {a.model_tool_calls} model tool calls</p>
    {record.prompt&&<div className="quality-card"><small>Saved prompt</small><p>{record.prompt}</p><strong>Model: {a.model||"none"} · {label(a.model_status)}</strong></div>}
    {a.mode==="agent"&&a.model_status!=="grounded_selection"&&<p className="notice">No guarantee of a completed semantic answer. Inspect tool observations below. If the model is unavailable, check Ollama; if the budget was reached, use a more focused prompt.</p>}
    <h3>Schema and extraction candidates</h3>
    <div className="chips">{(o.schema_fields||[]).map(f=><span key={f}>{label(f)}</span>)}</div>
    {Object.entries(o.candidates||{}).map(([field,values])=><div className="quality-card" key={field}><h4>{label(field)}</h4>{values.map((c,i)=><div key={i}><strong>{c.candidate}</strong><small> · {label(c.rule)} · suggested</small>{(c.evidence||[]).map(e=><EvidenceButton key={e.id} item={e} onSelect={onSelect}/>)}</div>)}</div>)}
    {(o.fields_without_unique_candidate||[]).length>0&&<p className="notice">Missing or ambiguous candidates: {o.fields_without_unique_candidate.map(label).join(", ")}.</p>}
    <h3>Selected evidence from prompt</h3>
    {a.selected?.length?a.selected.map((s,i)=><div className="quality-card" key={i}><small>{label(s.field)} · unverified model selection</small><strong>{s.source_value}</strong><EvidenceButton item={s.evidence} onSelect={onSelect}/></div>):<p className="muted">No model-selected fields. The automatic report and tool observations remain available.</p>}
    <h3>Source tables</h3>
    {(a.tables||[]).map(t=><details className="quality-card" key={t.id}><summary>{t.id} · page {t.page} · {t.rows} rows</summary>{t.headings.map(e=><EvidenceButton item={e} key={e.id} onSelect={onSelect}/>)}<small>{t.issues.join(", ")}</small></details>)}
    <h3>Advisory financial checks</h3>
    {(a.financial_checks||[]).length?(a.financial_checks||[]).map((f,i)=><div className="quality-card" key={i}><strong>{label(f.subtype)} · {f.passed}/{f.checked} checks</strong><small>Calculated sum of displayed balances: {f.calculated_sum}. Not an OCR value or approval decision.</small>{f.printed_total_evidence.map(e=><EvidenceButton item={e} key={e.id} onSelect={onSelect}/>)}</div>):<p className="muted">No eligible complete outstanding-invoice table. Existing financial interpretation is unchanged.</p>}
    <h3>Execution trace</h3><Trace items={a.trace||[]} onSelect={onSelect}/>
    <details><summary>Saved analysis JSON</summary><pre className="full-text">{JSON.stringify(a,null,2)}</pre></details>
  </div>
}
export default function AgentAnalysis({jobId,onSelect}){
  const path="/api/jobs/"+jobId+"/agent-analysis";
  const data=useResource(path);
  const [prompt,setPrompt]=useState(""),[mode,setMode]=useState("agent"),[model,setModel]=useState("qwen3.5:0.8b");
  const [current,setCurrent]=useState(null),[view,setView]=useState("automatic"),[busy,setBusy]=useState(false),[error,setError]=useState("");
  useEffect(()=>{if(data.data?.latest_prompt)setCurrent(v=>!v||data.data.latest_prompt.created_at>=v.created_at?data.data.latest_prompt:v)},[data.data]);
  async function submit(e){
    e.preventDefault();setBusy(true);setError("");
    try{
      const result=await post(path,{prompt:prompt.trim(),mode,model});
      setCurrent(result);setView("prompt");
    }catch(err){setError(err.message)}finally{setBusy(false)}
  }
  return <div className="tab-content agent-analysis">
    <h3>Document agent</h3>
    <p className="notice">Read-only tools inspect this PDF's saved native evidence. Local model results are suggestions, not approvals. No OCR rerun.</p>
    <form className="agent-form" onSubmit={submit}>
      <label>Prompt<textarea required maxLength={1000} value={prompt} onChange={e=>setPrompt(e.target.value)} placeholder={mode==="fast"?"Find text: Balance due":"Ask the agent to identify fields or inspect a table"}/></label>
      <div className="button-row">{defaults.map((p,i)=><button type="button" key={i} className="small-button" disabled={busy} onClick={()=>{setPrompt(p);setMode("agent")}}>{["Identify parties","Inspect balance","Understand tables","Extract invoice"][i]}</button>)}</div>
      <div className="button-row"><select aria-label="Agent mode" disabled={busy} value={mode} onChange={e=>setMode(e.target.value)}><option value="agent">Local agent · tool calling</option><option value="fast">Fast · exact text search</option></select>{mode==="agent"&&<select aria-label="Local model" disabled={busy} value={model} onChange={e=>setModel(e.target.value)}><option>qwen3.5:0.8b</option><option>qwen3.5:2b</option></select>}<button className="primary" disabled={busy||!prompt.trim()}>{busy?"Analyzing…":"Run analysis"}</button></div>
      {mode==="fast"&&<small>Enter Find text: followed by a literal source phrase. No LLM calls.</small>}
    </form>
    {(error||data.error)&&<p className="error" role="alert">{error||data.error}</p>}
    <div className="button-row"><button className={"small-button "+(view==="automatic"?"content-active":"")} onClick={()=>setView("automatic")}>Automatic analysis</button><button className={"small-button "+(view==="prompt"?"content-active":"")} disabled={!current} onClick={()=>setView("prompt")}>Latest prompt</button><button className="small-button" onClick={data.refresh}>Refresh</button></div>
    {data.loading&&!data.data&&<p>Loading analysis…</p>}
    <Report record={view==="automatic"?data.data?.automatic:current} onSelect={onSelect}/>
  </div>
}
