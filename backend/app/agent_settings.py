"""Studio agent configuration; the legacy CLI rules agent remains independent."""
import json
import os
import re
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]

CLOUD_PROVIDERS={"deepseek"}
CLOUD_MODELS={
    "deepseek":re.compile(r"deepseek-[a-z0-9_.-]+"),
}

DEFAULT={
    "enabled":True,"model":"qwen3.5:0.8b",
    "allowed_models":["qwen3.5:0.8b","qwen3.5:2b","qwen3.5:9b"],
    "provider":"ollama","deepseek_api_key":"",
    "num_ctx":8192,"num_predict":512,"num_thread":4,"num_gpu":None,
    "max_rounds":3,"automatic_rounds":3,"max_calls":6,
    "timeout_seconds":30,"budget_seconds":45,"keep_alive":"30m",
    "temperature":0,"think":False,
}

KNOWN_KEYS=set(DEFAULT)

def settings(path=None):
    cfg=json.loads(Path(path or ROOT/"config.json").read_text(encoding="utf-8"))
    supplied=cfg.get("studio_agent",{})
    if not isinstance(supplied,dict) or set(supplied)-KNOWN_KEYS:
        raise ValueError("Invalid studio_agent configuration keys")
    s={**DEFAULT,**supplied}
    provider=s["provider"]
    if provider not in ("ollama",*CLOUD_PROVIDERS):
        raise ValueError("Invalid provider")
    if provider=="ollama":
        names=s["allowed_models"]
        if (not isinstance(names,list) or not names or len(names)>16 or
            any(not isinstance(n,str) or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?(?::[A-Za-z0-9_.-]+)?",n) or n.casefold().endswith(("-cloud",":cloud")) for n in names)
            or s["model"] not in names):
            raise ValueError("Invalid local model allowlist")
    else:
        # Cloud provider — model must match provider pattern
        pattern=CLOUD_MODELS[provider]
        if not isinstance(s["model"],str) or not pattern.fullmatch(s["model"]):
            raise ValueError("Invalid cloud model name for provider "+provider)
        if not isinstance(s.get("deepseek_api_key",""),str):
            raise ValueError("Invalid deepseek_api_key")
        # Env var overrides blank config value — keeps key out of version control
        if not s["deepseek_api_key"]:
            s["deepseek_api_key"]=os.environ.get("DEEPSEEK_API_KEY","")
    for k,l,h in (("num_ctx",2048,32768),("num_predict",64,2048),("num_thread",1,32),
                  ("max_rounds",1,6),("automatic_rounds",1,6),("max_calls",1,16),
                  ("timeout_seconds",1,120),("budget_seconds",1,180)):
        if type(s[k]) is not int or not l<=s[k]<=h:
            raise ValueError("Invalid "+k)
    if s["num_gpu"] is not None and (type(s["num_gpu"]) is not int or not 0<=s["num_gpu"]<=128):
        raise ValueError("Invalid num_gpu")
    if type(s["enabled"]) is not bool or type(s["think"]) is not bool or not isinstance(s["temperature"],(int,float)) or not 0<=s["temperature"]<=1:
        raise ValueError("Invalid studio_agent inference options")
    if not isinstance(s["keep_alive"],str) or not re.fullmatch(r"(?:0|[1-9]\d{0,2}[smh])",s["keep_alive"]):
        raise ValueError("Invalid keep_alive")
    return s


def options(s):
    o={k:s[k] for k in ("temperature","num_ctx","num_predict","num_thread")}
    if s["num_gpu"] is not None:
        o["num_gpu"]=s["num_gpu"]
    return o
