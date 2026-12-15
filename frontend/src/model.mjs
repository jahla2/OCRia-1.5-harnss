export const ROLES=[["date","Date"],["activity","Activity"],["reference","Reference"],["due_date","Due date"],["invoice_amount","Invoice"],["payment","Payment"],["balance","Balance"]];
export const ACTIVE=new Set(["queued","running"]);
export const RESULT_STATES=new Set(["awaiting_review","approved","rejected","failed"]);
export const text=(value)=>value==null||value===""?"—":String(value);
export const label=(value)=>text(value).replaceAll("_"," ");
export const elapsed=(seconds)=>typeof seconds==="number"&&Number.isFinite(seconds)?(seconds<1?(seconds*1000).toFixed(1)+" ms":seconds.toFixed(3)+" s"):"—";
export function rowsFrom(canonical) {
  return (canonical?.statements||[]).flatMap((statement,i)=>
    (statement.rows||[]).map(row=>({...row,statementNumber:i+1,key:i+":"+row.id})));
}
export function filterRows(rows,query,filter,page) {
  const q=query.trim().toLowerCase();
  return rows.filter(r=>(filter==="all"||r.status===filter)&&(!page||r.page===page)&&
    (!q||[r.id,r.transaction_type,...Object.values(r.fields||{}).map(f=>f.text)].some(v=>String(v??"").toLowerCase().includes(q))));
}
export function evidenceOnPage(rows,page) {
  return rows.filter(r=>r.page===page).flatMap(r=>Object.entries(r.fields||{}).filter(([,f])=>validBox(f.bbox))
    .map(([role,field])=>({key:r.key+":"+role,row:r,role,field})));
}
export function validBox(b) {
  return Array.isArray(b)&&b.length===4&&b.every(Number.isFinite)&&b[2]>b[0]&&b[3]>b[1];
}
export function compatibleGeometry(native,viewport) {
  if(!native||!viewport||![native.width,native.height,viewport.width,viewport.height].every(v=>Number.isFinite(v)&&v>0))return false;
  // Source boxes are documented top-left points. Suppress on page-size mismatch.
  return Math.abs(native.width-viewport.width)<=Math.max(2,viewport.width*.015)&&
    Math.abs(native.height-viewport.height)<=Math.max(2,viewport.height*.015);
}
export function financialSummary(canonical) {
  const s=canonical?.statements||[];
  const validations=s.map(v=>v.validation||{});
  return {passed:validations.reduce((a,v)=>a+(v.passed||0),0),mismatches:validations.reduce((a,v)=>a+(v.mismatches||0),0),
    unverifiable:validations.reduce((a,v)=>a+(v.unverifiable||0),0),count:s.length,
    status:s.length===0?"not evaluated":validations.every(v=>v.status==="consistent")?"consistent":"review"};
}
