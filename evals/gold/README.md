# Gold concept lists

One file per topic: `rag.json`, `ml.json`. Each is a list of 25 to 40 concepts a strong candidate should know, each big enough for one or two
interview questions. The concepts were **extracted from the named sources below, without looking at a generated roadmap** (otherwise the list
copies what is being measured), and then **reviewed by the author**. The lists are frozen: they were committed before any recall number was
computed.

## Sources (read on 22 December 2026)

**RAG** (`rag.json`: 31 core, and 7 extended of which 5 are from the survey only and 2 from the documentation only)

- Gao et al., *Retrieval-Augmented Generation for Large Language Models: A Survey*, [arXiv 2312.10997](https://arxiv.org/abs/2312.10997), version 5.
- LlamaIndex Framework documentation, `https://developers.llamaindex.ai/python/framework/`: the RAG tutorial (`understanding/rag`),
  evaluation (`understanding/evaluating`), `getting_started/concepts`, `use_cases/q_and_a`, the RAG pages under `optimizing`, and the component
  guides for loading, indexing, storing, embeddings, rerankers, retrievers, postprocessors, routers, response synthesis, chat engines, response
  modes and evaluation.

**Machine learning** (`ml.json`: 17 core, and 21 extended, all from the textbook only)

- GATE 2027, *DA Data Science and Artificial Intelligence* syllabus, [Section 6: Machine Learning](https://gate2027.iitm.ac.in/static/doc/GATE2027_Syllabus/DA_GATE2027_Syllabus.pdf).
  Other sections are not used.
- James, Witten, Hastie, Tibshirani and Taylor, *An Introduction to Statistical Learning, with Applications in Python* (2023): the table of
  contents in the publisher's [front matter](https://link.springer.com/book/10.1007/978-3-031-38747-0). Only the contents pages were used.

## Extraction method

1. A concept is listed only if a source has it as a heading, a syllabus item or a named technique. Each entry's `sources` field says where.
2. Concepts found in both sources come first in each file, then those from one source. Nothing was added to reach a count.
3. Aliases and descriptions are written for this list, not copied from the sources. Aliases are only there to help matching.
4. Closely related items are merged into one concept, for example k-means with k-medoids, leave-one-out with k-fold cross-validation, and the
   linkage methods with hierarchical clustering.
5. The survey and textbook have more items than 40 concepts can hold. Left out of the RAG list: single papers and tools, and narrow engineering
   topics (multi-tenancy, caching, persistence), and the umbrella labels "Advanced RAG" and "Modular RAG", whose parts are already listed.
   Left out of the ML list: the survival analysis and multiple testing chapters, all lab sections, and narrower sections such as local regression,
   BART, multi-class SVMs, double descent and matrix completion.

Choosing which single-source items to keep and which to merge is a judgement call, which is why the two tiers are scored separately.

## File format

```json
{
  "topic": "RAG",
  "concepts": [
    {"id": "chunking", "name": "Chunking", "tier": "core", "aliases": ["text splitting"], "description": "Cutting documents into pieces.",
     "sources": ["Survey: section", "Documentation: heading"]}
  ]
}
```

- `id`, `name` and `tier` (`core` or `extended`) are required, and ids must be unique. `sources` records where the concept was found.
- `aliases` are other names for the same thing. `description` is one line. Both make the suggested matches much better.

## Matching and review

Matches are **matched by two independent LLM judges; the author resolved disagreements**. This replaced a review of the automatic suggestions by
the author, and was decided on 22 December 2026, before any recall number was computed. The gold lists did not change.

1. Each judge gets the same packet: all the roadmap's concepts (title, description, key terms) and all the gold concepts (id, name, aliases,
   description). It holds no automatic suggestion and no `core`/`extended` label, and the gold concepts are shuffled, because the file order
   would give the tiers away.
2. For each gold concept a judge picks the ONE roadmap concept that really teaches it, or NONE. "Really teaches" means a learner who studied it
   could answer a basic interview question on the gold concept. A passing mention is not enough, and an unsure judge picks NONE. One roadmap
   concept may be used for several gold concepts.
3. Where the two judges give the same answer, that is the verdict. Where they differ, the author decides.
4. The share of gold concepts on which the judges agreed is reported with the recall numbers.

`python -m scripts.run_eval match --gold rag --roadmap ID` (from `backend/`) writes `evals/results/rag-<id>-matches.csv`, one row per gold
concept, with suggestions from name matching and the local embedding model (the judges do not see them). The verdicts go in its `verdict` column:
the slug or title of the right concept, or `n` for none. Then run `recall`. While rows are blank the result says `"reviewed": false` and is not
a number to publish.

## Scoring rules

1. Every concept has a `tier`: **core** if it was found in both of its topic's sources, **extended** if it was found in one.
2. The headline number is **core recall**. **Full recall** (core and extended together) is reported beside it, with the number of concepts in the
   roadmap.
3. Every row gets a verdict as described above. One generated concept may be given to several gold concepts, only if it really teaches each
   one. The result reports how many concepts were used more than once.
4. Every gold concept counts in the total, taken from the gold file: the review file must have each one exactly once.
5. A result is publishable only when every row has a verdict.
