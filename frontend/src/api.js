import {useCallback,useEffect,useState} from "react";

export async function request(path,options={}) {
  const response=await fetch(path,{cache:"no-store",...options,headers:{Accept:"application/json",...options.headers}});
  if(!response.ok){
    let message="HTTP "+response.status;
    try{
      const detail=(await response.json()).detail;
      if(typeof detail==="string")message=detail;
      else if(Array.isArray(detail))message=detail.map(x=>(x.loc||[]).join(".")+": "+x.msg).join("; ");
    }catch{}
    const error=new Error(message);error.status=response.status;throw error;
  }
  return response.json();
}
export function post(path,body) {
  return request(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
}

// Sequential polling, abort on resource changes, keep previously loaded data
// on transient errors. Never display a previous document under a new ID.
export function useResource(path,interval=0,untilReady=false) {
  const [state,setState]=useState({path:null,data:null,error:null,loading:false});
  const [generation,setGeneration]=useState(0);
  const refresh=useCallback(()=>setGeneration(v=>v+1),[]);
  useEffect(()=>{
    if(!path)return;
    let alive=true,timer;
    const controller=new AbortController();
    setState(s=>s.path===path?{...s,loading:!s.data,error:null}:{path,data:null,error:null,loading:true});
    async function load(){
      let completed=false;
      try{
        const data=await request(path,{signal:controller.signal});
        completed=untilReady&&data?.automatic_analysis_ready===true;
        if(alive)setState({path,data,error:null,loading:false});
      }catch(error){
        if(alive)setState(s=>({path,data:s.path===path?s.data:null,error:error.message,loading:false}));
      }finally{
        if(alive&&interval&&!completed)timer=setTimeout(load,interval);
      }
    }
    load();
    return()=>{alive=false;clearTimeout(timer);controller.abort();};
  },[path,interval,generation,untilReady]);
  return {...(state.path===path&&path?state:{data:null,error:null,loading:!!path}),refresh};
}
