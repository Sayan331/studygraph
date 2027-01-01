"""API helpers for models."""
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Depends
from pydantic import BaseModel

from app.llm import gateway
from app.llm.gateway import LLMOverrides, load_models
from app.api.throttle import rate_limit

router = APIRouter(prefix="/models", tags=["models"])

THINKING_LEVELS = ["default", "low", "medium", "high"]


class ModelOption(BaseModel):
    id: str
    label: str
    thinking: bool
    note: str = ""
    cost_hint: str = ""


class ProviderModels(BaseModel):
    default_cheap: str
    default_strong: str
    live_verified: bool = True
    models: list[ModelOption]


class ModelsView(BaseModel):
    providers: dict[str, ProviderModels]
    thinking_levels: list[str]


def _options(provider: str) -> list[ModelOption]:
    cfg: dict[str, Any] = load_models()[provider]
    out: dict[str, ModelOption] = {}
    for tier in ("cheap", "strong"):
        out[cfg[tier]] = ModelOption(id=cfg[tier], label=cfg[tier].split("/", 1)[-1], thinking=False)
    for entry in cfg.get("allowed", []) or []:
        out[entry["model"]] = ModelOption(id=entry["model"], label=entry.get("label", entry["model"]), thinking=bool(entry.get("thinking", False)),
                                          note=entry.get("note", "") or "", cost_hint=entry.get("cost_hint", "") or "")
    return list(out.values())


@router.get("", response_model=ModelsView, dependencies=[Depends(rate_limit("public"))])
async def list_models() -> ModelsView:
    """Every configured provider with its default models and the models a learner may pick instead."""
    providers = {name: ProviderModels(default_cheap=cfg["cheap"], default_strong=gateway.default_model(name, "strong"), live_verified=cfg.get("live_verified", True) is not False, models=_options(name))
                 for name, cfg in load_models().items() if isinstance(cfg, dict) and "cheap" in cfg and "strong" in cfg}
    return ModelsView(providers=providers, thinking_levels=THINKING_LEVELS)


def validate_overrides(provider: str, cheap: str | None, strong: str | None, thinking: str | None) -> LLMOverrides:
    if provider not in load_models():
        raise ValueError(f"Provider '{provider}' is not configured yet.")
    allowed = {o.id for o in _options(provider)}
    for name, value in (("cheap", cheap), ("strong", strong)):
        if value and value not in allowed:
            raise ValueError(f"The {name} model '{value}' is not in the allow-list for {provider}; see GET /models.")
    if thinking and thinking not in THINKING_LEVELS:
        raise ValueError(f"Thinking level must be one of {', '.join(THINKING_LEVELS)}.")
    level = None if thinking in (None, "", "default") else thinking
    return LLMOverrides(cheap_model=cheap or None, strong_model=strong or None, thinking=level)  # type: ignore[arg-type]


async def apply_llm_overrides(
    x_llm_provider: Annotated[str, Header(alias="X-LLM-Provider")] = "gemini",
    x_llm_model_cheap: Annotated[str | None, Header(alias="X-LLM-Model-Cheap")] = None,
    x_llm_model_strong: Annotated[str | None, Header(alias="X-LLM-Model-Strong")] = None,
    x_llm_thinking: Annotated[str | None, Header(alias="X-LLM-Thinking")] = None,
) -> None:
    provider = x_llm_provider.strip().lower()
    if provider not in load_models():
        return
    try:
        overrides = validate_overrides(provider, x_llm_model_cheap, x_llm_model_strong, x_llm_thinking)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err)) from None
    gateway.llm_overrides.set(overrides)
