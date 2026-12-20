"""StashDB (stash-box) GraphQL metadata client for adult VOD enrichment.

Kodi-independent: uses only the Python standard library (urllib.request, json)
so unit tests run offline. Pass an injectable http_post_bytes callable to avoid
any real network access.

Schema notes (verified against the current stash-box schema at
github.com/stashapp/stash-box and the Stash app's stash-box client, which is
generated directly against https://stashdb.org/graphql):
- Scene cover images are exposed as ``images { url }``. The old scalar ``image``
  field no longer exists and there is no ``cover`` field.
- ``date`` is the scene date field (deprecated upstream in favor of
  ``release_date``, but still served by the production API).
- Performers are wrapped in PerformerAppearance: ``performers { performer { name } }``.
- Full-text search is ``searchScenes(term:, per_page:)`` returning
  ``{ count, scenes }``; ``findScenes`` only accepts IDs.
"""

import json
import urllib.request
from typing import Callable, Dict, Optional

from .models import VodMetadata

STASHDB_ENDPOINT = "https://stashdb.org/graphql"

_SCENE_SEARCH_QUERY = """
query SearchScenes($search: String!) {
  searchScenes(term: $search, per_page: 5) {
    count
    scenes {
      id
      title
      details
      date
      images { url }
      studio { name }
      performers { performer { name } }
    }
  }
}
"""


class StashDbClient:
    """Searches stashdb.org for scenes and maps the first result to VodMetadata.

    Never raises: any transport, JSON, or GraphQL error returns None.
    """

    def __init__(
        self,
        api_key: str,
        endpoint: str = STASHDB_ENDPOINT,
        http_post_bytes: Optional[Callable[[str, Dict[str, str], bytes], bytes]] = None,
    ) -> None:
        self.api_key = api_key
        self.endpoint = endpoint
        self.http_post_bytes = http_post_bytes

    def _post(self, payload: dict) -> dict:
        """POST a GraphQL payload to the endpoint; raises on any failure."""
        body = json.dumps(payload).encode("utf-8")
        headers = {"ApiKey": self.api_key, "Content-Type": "application/json"}
        if self.http_post_bytes is not None:
            raw = self.http_post_bytes(self.endpoint, headers, body)
        else:
            req = urllib.request.Request(
                self.endpoint, data=body, headers=headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
        return json.loads(raw.decode("utf-8"))

    def search_scene(self, query: str) -> Optional[VodMetadata]:
        """Search scenes by text; maps the FIRST scene. None on any error."""
        try:
            data = self._post(
                {"query": _SCENE_SEARCH_QUERY, "variables": {"search": query}}
            )
            if data.get("errors"):
                return None
            result = (data.get("data") or {}).get("searchScenes") or {}
            scenes = result.get("scenes") or []
            if not scenes:
                return None
            scene = scenes[0]

            date_str = scene.get("date") or scene.get("release_date") or ""

            poster_url = ""
            for image in scene.get("images") or []:
                if image.get("url"):
                    poster_url = image["url"]
                    break

            studio = scene.get("studio") or {}
            performers = []
            for appearance in scene.get("performers") or []:
                name = (appearance.get("performer") or {}).get("name")
                if name:
                    performers.append(name)

            return VodMetadata(
                media_type="adult",
                title=scene.get("title") or "",
                overview=scene.get("details") or "",
                date=date_str,
                year=date_str[:4] if date_str else "",
                poster_url=poster_url,
                studio=studio.get("name") or "",
                performers=performers,
                external_id="stashdb-%s" % scene.get("id", ""),
            )
        except Exception:
            return None
