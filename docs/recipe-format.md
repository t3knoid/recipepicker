# Recipe file format

Each recipe is one YAML file in `recipes/`, named after its slug, for example `recipes/chicken-adobo.yaml`:

```yaml
title: Chicken Adobo
slug: chicken-adobo
servings: 4                 # optional; enables "scale to N servings"
yield_unit: servings        # or cookies, loaves, cups… (omitted when "servings")
prep_time: 10 min
cook_time: 45 min
tags: [Filipino, Chicken]
source:                     # all optional
  name: Lola
  url: https://…
  author: …
  notes: halved the vinegar
ingredients:
- items:
  - 2 lbs chicken thighs
  - 1/2 cup soy sauce
- name: Aromatics           # sub-list
  items:
  - 6 cloves garlic, smashed
instructions: <ol><li>Marinate…</li><li>Simmer…</li></ol>   # HTML from the editor
notes: <p>Better the next day.</p>
draft: true                 # only while unpublished; omitted once published
created: '2026-12-13T12:40:17+00:00'
updated: '2026-12-13T12:40:17+00:00'
```

You can edit the files by hand as well. The app picks up changes immediately. Files are written with Unix (LF) line endings.

## Scaling

Each ingredient line can start with a quantity: `2`, `1.5`, `1/2`, `1 1/2`, `½`, `1½` or `2-3`. That number scales. The rest of the line stays as written.
* A recipe with `servings` gets a −/+ servings control.
* A recipe without it gets ½× / 1× / 2× / 3× buttons.
* The scaled amount is kept in the URL (`?servings=6`), so you can share it.
