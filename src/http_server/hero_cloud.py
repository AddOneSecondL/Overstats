"""Use the selected local account for the same hero tree as the public API."""
from ..modules.dashen_hero_treemap import DashenHeroTreemapModule, DashenHeroTreemapQuery, normalize_treemap_mode
from ..modules.dashen_hero_treemap.mini_program import get_hero_module_mode
from ..modules.errors import ModuleError
from ..modules.season_config import get_dashen_current_season


async def preview_hero_cloud(body, client):
    season = body.get("season")
    fallback = body.get("include_previous_season", True)
    if season is not None and (type(season) is not int or not 1 <= season <= get_dashen_current_season()):
        raise ValueError
    if type(fallback) is not bool or get_hero_module_mode() != 0:
        raise ValueError
    query = DashenHeroTreemapQuery(customer_token="local-self", season=season,
        include_previous_season=fallback, mode=normalize_treemap_mode(body.get("mode")))
    try:
        output = await DashenHeroTreemapModule(api_client=client).query_treemap(query)
    except ModuleError as exc:
        if exc.error == "hero_treemap_empty":
            return {"ok": False, "error": exc.error}
        raise
    return output.to_dict()
