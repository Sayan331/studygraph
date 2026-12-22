# Gold concept lists

One file per topic: `rag.json`, `ml.json`. Each is a list of the concepts a strong candidate must know, **written by a person, without looking at
a generated roadmap first** (otherwise the list copies the model and the recall number means nothing). Aim for 25 to 40 concepts.

```json
{
  "topic": "RAG",
  "concepts": [
    {"id": "chunking", "name": "Chunking", "aliases": ["text splitting"], "description": "Cutting documents into retrievable pieces."},
    {"id": "bm25", "name": "BM25", "aliases": ["sparse retrieval"], "description": "Keyword ranking by term frequency and rarity."}
  ]
}
```

- `id` and `name` are required, and ids must be unique.
- `aliases` are other names for the same thing. `description` is one line. Both make the suggested matches much better.

## Matching and review

`python -m scripts.run_eval match --gold rag --roadmap ID` (from `backend/`) writes `evals/results/rag-<id>-matches.csv`, one row per gold concept:

- **exact**: a name or alias equals a generated title. The verdict is already `y`.
- **similar** / **weak**: suggested by the local embedding model from the meaning of both texts.
- **none**: nothing close enough; the three nearest are still listed.

Fill the `verdict` column: `y` (the suggestion is right), `n` (the roadmap has no concept for it), or the slug or title of the right concept
(all of them are in the `-concepts.csv` file next to it). One generated concept may cover two gold concepts; the result reports how often.
Then run `recall`. While rows are blank the result says `"reviewed": false` and is not a number to publish.
