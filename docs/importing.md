# Importing recipes (experimental)

The import scaffold lives in `recipebox/importers/`.

## From text, with a language model

`llm.recipe_from_text()` turns free text, such as an Instagram caption, into a structured
recipe. It works with any OpenAI-compatible endpoint: llama.cpp, Ollama, or Cloudflare Workers
AI.

```bash
export RECIPEBOX_LLM_BASE_URL=http://localhost:8080/v1  RECIPEBOX_LLM_MODEL=local
python -m recipebox import-text caption.txt --source-url https://www.instagram.com/p/… --source-name "@chef"
```

The recipe is saved with `needs_review: true`, so check it in the editor before publishing.
Settings: `RECIPEBOX_LLM_BASE_URL`, `RECIPEBOX_LLM_MODEL` and `RECIPEBOX_LLM_API_KEY` (see
[`.env.example`](../.env.example)).

## From Instagram saved posts (future)

`instagram.list_saved_posts()` reads `saved_collections.json` from Instagram's *Download your
information* export. No scraping or login is needed:

```bash
python -m recipebox list-instagram saved_collections.json --collection Recipes
```

Still to do: fetching captions automatically (`instagram.fetch_caption`). The module's
docstring lists the options.
