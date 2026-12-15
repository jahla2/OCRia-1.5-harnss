import test from "node:test";
import assert from "node:assert/strict";
import {rowsFrom,filterRows,evidenceOnPage,compatibleGeometry,financialSummary,elapsed} from "../src/model.mjs";
const canonical={statements:[{validation:{passed:2,mismatches:0,unverifiable:0,status:"consistent"},rows:[
  {id:"p1:r0",page:1,status:"validated",fields:{activity:{text:"Invoice A",bbox:[1,2,3,4]}}},
  {id:"p2:r0",page:2,status:"review_required",fields:{activity:{text:"Payment B",bbox:[1,2,3,4]},reference:{text:"B",bbox:null}}}
]}]};
test("row filtering and source geometry",()=>{
 const rows=rowsFrom(canonical);
 assert.equal(filterRows(rows,"payment","all",null).length,1);
 assert.equal(filterRows(rows,"","review_required",1).length,0);
 assert.equal(evidenceOnPage(rows,2).length,1);
 assert.equal(evidenceOnPage(rows,1)[0].field.text,"Invoice A");
});
test("dimension mismatch suppresses overlays",()=>{
 assert.equal(compatibleGeometry({width:595,height:842},{width:595,height:842}),true);
 assert.equal(compatibleGeometry({width:595,height:842},{width:842,height:595}),false);
 assert.equal(compatibleGeometry(null,{width:595,height:842}),false);
});
test("financial totals and latency are not invented",()=>{
 assert.deepEqual(financialSummary(canonical),{passed:2,mismatches:0,unverifiable:0,count:1,status:"consistent"});
 assert.equal(financialSummary(null).status,"not evaluated");
 assert.equal(elapsed(.014),"14.0 ms");assert.equal(elapsed(null),"—");
});
