# WB-11 (Trello YVCb5HAF) — JS test suite (`node --test tests/*.mjs`), containerised.
#
# These tests are dependency-free by design (they read static/js/*.js source
# directly and wrap it in `new Function(...)` — see tests/test_settings_schema.mjs
# for the pattern), so this image only needs Node itself plus the source
# trees the tests actually read (static/, templates/, tests/).
FROM node:22-alpine

WORKDIR /app

COPY static ./static
COPY templates ./templates
COPY tests ./tests

# node:22-alpine already ships a `node` user/group at uid/gid 1000 (its own
# convention for running as non-root) -- reuse it instead of creating a
# second one, which collides on the gid (`addgroup -g 1000` fails: "gid
# '1000' in use", confirmed 2026-08-20 running this for real).
RUN chown -R node:node /app
USER node

# Shell form so the glob expands (node --test does not glob its own argv).
CMD ["sh", "-c", "node --test tests/*.mjs"]
