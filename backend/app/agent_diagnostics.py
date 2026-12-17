"""Read-only Ollama connectivity/loaded-model checks and opt-in tool smoke test."""
import argparse
import json
import time
import urllib.request
from .agent_settings import settings,options
from .ollama_client import NoRedirect,ollama_chat
from .agent_core import Evidence


def request(path,body=None):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    req=urllib.request.Request("http://127.0.0.1:11434"+path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type":"application/json"})
    with opener.open(req,timeout=3) as r:
        data=r.read(512*1024+1)
        if len(data)>512*1024:
            raise ValueError("Response too large")
        return json.loads(data)


def health():
    try:
        cfg=settings()
    except (ValueError,OSError) as exc:
        return {"status":"invalid_config","error_code":type(exc).__name__}
    provider=cfg.get("provider","ollama")
    result={"status":"unavailable","provider":provider,"model":cfg["model"],"enabled":cfg["enabled"],
            "options":options(cfg),"limits":{k:cfg[k] for k in ("automatic_rounds","max_calls","timeout_seconds","budget_seconds")},
            "gpu_mode":"automatic" if cfg["num_gpu"] is None else "explicit"}
    # Cloud providers (DeepSeek etc.) don't expose a local /api/tags endpoint.
    if provider!="ollama":
        result["status"]="cloud"
        result["model_installed"]=True  # assumed; key validation happens at inference time
        return result
    try:
        tags=request("/api/tags")
        installed=[m.get("name",m.get("model")) for m in tags.get("models",[])]
        result.update(status="reachable",model_installed=cfg["model"] in installed,installed_models=installed)
        running=request("/api/ps").get("models",[])
        result["loaded_models"]=[{k:v for k,v in m.items() if k in ("name","model","size_vram","size","context_length")} for m in running]
        if result["model_installed"]:
            try:
                result["capabilities"]=request("/api/show",{"model":cfg["model"]}).get("capabilities",[])
            except Exception as exc:
                result["capability_error"]=type(exc).__name__
    except Exception as exc:
        result["error_code"]=type(exc).__name__
    return result


def smoke():
    cfg=settings()
    t=time.monotonic()
    try:
        reply=ollama_chat(cfg["model"],[{"role":"user","content":"Call list_tables now, with no arguments. Do not answer with text."}],cfg["timeout_seconds"],cfg)
        trace=[]
        index=Evidence({"pages":[]},{"tables":[]},{"fields":{}})
        for call in reply.get("message",{}).get("tool_calls",[])[:cfg["max_calls"]]:
            fn=call.get("function",{})
            # Smoke is intentionally limited to a harmless empty-table tool.
            if fn.get("name")=="list_tables" and fn.get("arguments")=={}:
                trace.append({"tool":"list_tables","observation":index.call("list_tables",{})})
        return {"status":"passed" if trace else "no_expected_tool_call","model":cfg["model"],
                "elapsed_ms":round((time.monotonic()-t)*1000,2),"trace":trace}
    except Exception as exc:
        return {"status":"failed","error_code":type(exc).__name__,"model":cfg["model"]}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--smoke",action="store_true")
    args=p.parse_args()
    print(json.dumps(health(),indent=2))
    if args.smoke:
        outcome=smoke()
        print(json.dumps(outcome,indent=2))
        if outcome["status"]!="passed":
            raise SystemExit(1)
