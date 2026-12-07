"""
apps/social — the daily social briefing's publishing pipeline (SNOW-1631).

SNOW-1630 built the briefing (``apps.public.social_briefing``) and its slide
pages; this app posts it. One ``SocialPost`` per day carries the day's resort,
caption, slide images and every Meta id it has been given, through three
steps: prepare (``prepare_social_briefing``), render (GitHub Actions,
``bin/render-social-briefing``, reporting back through ``api.py``) and publish
(``publish_social_briefing``). Staff watch and steer it at ``/_social/``.
Why the slides are photographed in CI:
docs/decisions/the-social-briefing-is-photographed-in-ci.md.
"""
