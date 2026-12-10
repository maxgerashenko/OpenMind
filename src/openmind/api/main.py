"""FastAPI application exposing OpenMind crawling, storage, criteria, and presets."""

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from openmind.config import Settings, get_settings
from openmind.criteria import list_criteria
from openmind.models import (
    BusinessIdea,
    CrawlRequest,
    CriterionDefinition,
    DiscoveryRun,
    PainPoint,
    PresetEvaluation,
    RawSignal,
    SelectionPreset,
)
from openmind.pipeline import run_discovery_pipeline
from openmind.presets import BUILTIN_PRESETS, evaluate_idea_with_preset
from openmind.storage.db import Database


class EvaluatedIdeaResponse(BaseModel):
    """Business idea paired with its evaluation under a selection preset."""

    idea: BusinessIdea
    evaluation: PresetEvaluation


class RunDetailResponse(BaseModel):
    """Complete saved data and preset-ranked ideas for a discovery run."""

    run: DiscoveryRun
    preset: SelectionPreset
    signals: list[RawSignal]
    pain_points: list[PainPoint]
    ideas: list[EvaluatedIdeaResponse]


class CreatePresetRequest(BaseModel):
    """Payload to create or update a custom selection preset."""

    id: str = Field(min_length=2, pattern=r"^[a-z0-9_-]+$")
    name: str = Field(min_length=2)
    description: str = ""
    target_builder: str = ""
    weights: dict[str, float]
    min_criterion_scores: dict[str, float] = Field(default_factory=dict)
    min_selected_score: float = Field(default=70.0, ge=0.0, le=100.0)
    min_validate_score: float = Field(default=55.0, ge=0.0, le=100.0)


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    """Build and configure the FastAPI app."""
    cfg = settings or get_settings()
    database = db or Database.from_settings(cfg)

    app = FastAPI(
        title="OpenMind API",
        description="Crawl pain points, persist research data, and validate ideas with criteria & selection presets.",
        version="0.1.0",
    )
    app.state.settings = cfg
    app.state.db = database

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "llm_provider": cfg.llm_provider}

    @app.get("/criteria", response_model=list[CriterionDefinition])
    def get_criteria() -> list[CriterionDefinition]:
        return list_criteria()

    @app.get("/presets", response_model=list[SelectionPreset])
    def get_presets() -> list[SelectionPreset]:
        return database.list_presets()

    @app.post("/presets", response_model=SelectionPreset, status_code=201)
    def save_preset(payload: CreatePresetRequest) -> SelectionPreset:
        preset = SelectionPreset(
            id=payload.id,
            name=payload.name,
            description=payload.description,
            target_builder=payload.target_builder,
            weights=payload.weights,
            min_criterion_scores=payload.min_criterion_scores,
            min_selected_score=payload.min_selected_score,
            min_validate_score=payload.min_validate_score,
            is_builtin=False,
        )
        try:
            return database.save_preset(preset)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/presets/{preset_id}")
    def delete_preset(preset_id: str) -> dict[str, bool]:
        try:
            deleted = database.delete_preset(preset_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found.")
        return {"deleted": True}

    @app.post("/runs", response_model=RunDetailResponse, status_code=201)
    async def create_run(request: CrawlRequest) -> RunDetailResponse:
        preset = database.get_preset(request.preset_id)
        if preset is None:
            raise HTTPException(
                status_code=404, detail=f"Selection preset '{request.preset_id}' not found."
            )
        run = await run_discovery_pipeline(request=request, db=database, settings=cfg)
        return _build_run_detail(database, run, preset)

    @app.get("/runs", response_model=list[DiscoveryRun])
    def list_runs(limit: int = Query(default=50, ge=1, le=200)) -> list[DiscoveryRun]:
        return database.list_runs(limit=limit)

    @app.get("/runs/{run_id}", response_model=RunDetailResponse)
    def get_run(run_id: str, preset_id: str | None = None) -> RunDetailResponse:
        run = database.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
        selected_preset = (
            database.get_preset(preset_id or run.preset_id) or BUILTIN_PRESETS[0]
        )
        return _build_run_detail(database, run, selected_preset)

    @app.get("/runs/{run_id}/export", response_class=PlainTextResponse)
    def export_run(run_id: str, preset_id: str | None = None) -> PlainTextResponse:
        try:
            md = database.export_run_markdown(run_id=run_id, preset_id=preset_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return PlainTextResponse(md, media_type="text/markdown")

    @app.get("/ideas", response_model=list[EvaluatedIdeaResponse])
    def list_ideas(
        preset_id: str = "bootstrapped_micro_saas",
        run_id: str | None = None,
    ) -> list[EvaluatedIdeaResponse]:
        preset = database.get_preset(preset_id)
        if preset is None:
            raise HTTPException(
                status_code=404, detail=f"Selection preset '{preset_id}' not found."
            )
        ideas = database.get_ideas(run_id=run_id)
        evaluated = [
            EvaluatedIdeaResponse(
                idea=idea, evaluation=evaluate_idea_with_preset(idea, preset)
            )
            for idea in ideas
        ]
        evaluated.sort(key=lambda item: item.evaluation.weighted_score, reverse=True)
        return evaluated

    @app.post("/ideas/{idea_id}/evaluate", response_model=PresetEvaluation)
    def evaluate_single_idea(
        idea_id: str, preset_id: str = "bootstrapped_micro_saas"
    ) -> PresetEvaluation:
        idea = database.get_idea(idea_id)
        if idea is None:
            raise HTTPException(status_code=404, detail=f"Idea '{idea_id}' not found.")
        preset = database.get_preset(preset_id)
        if preset is None:
            raise HTTPException(
                status_code=404, detail=f"Selection preset '{preset_id}' not found."
            )
        return evaluate_idea_with_preset(idea, preset)

    return app


def _build_run_detail(
    database: Database,
    run: DiscoveryRun,
    preset: SelectionPreset,
) -> RunDetailResponse:
    signals = database.get_signals(run.id)
    pain_points = database.get_pain_points(run.id)
    ideas = database.get_ideas(run.id)
    evaluated = [
        EvaluatedIdeaResponse(
            idea=idea, evaluation=evaluate_idea_with_preset(idea, preset)
        )
        for idea in ideas
    ]
    evaluated.sort(key=lambda item: item.evaluation.weighted_score, reverse=True)
    return RunDetailResponse(
        run=run,
        preset=preset,
        signals=signals,
        pain_points=pain_points,
        ideas=evaluated,
    )


app = create_app()
