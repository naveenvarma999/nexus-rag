# Retrieval evaluation

Hybrid search with smaller chunks finds the answer for 93.5% of held-out questions, up from 73.1%. The 95% interval for the improvement is 17.4 to 23.2 percentage points.

## Method

- **Data:** SQuAD 1.1 development set, 48 Wikipedia articles with questions written by people. The articles become 102 documents of at most 20,000 characters, all owned by one user.
- **Correct result:** a retrieved chunk contains the full answer text at its real position in the right document.
- **Recall:** share of questions with a correct chunk among those sent to the model.
- **MRR:** average of 1 / position of the first correct chunk. Higher means it appears earlier.
- **Fair comparison:** bigger chunks find more simply by being bigger, so every setup sends about 6,000 characters.
- **No peeking:** settings were chosen on 24 articles. The final table uses 1,000 questions from the other 24.
- **Intervals:** resampled by article, because questions about one article are related.
- **Embeddings:** WordLlama (256 dimensions), a small model that runs offline. The app uses Amazon Titan, which has **not** been measured here.

## Final result (test articles, 1,000 questions)

| Chunks | Search | Recall | MRR | Recall, reworded questions |
|---|---|---|---|---|
| Fixed 1,200, top 5 (original) | Vector | 0.731 | 0.554 | 0.607 |
| Fixed 1,200, top 5 | Hybrid | 0.887 | 0.730 | 0.796 |
| Sentence 800, top 8 | Vector | 0.811 | 0.603 | 0.718 |
| Sentence 800, top 8 | Keyword | 0.947 | 0.845 | 0.871 |
| **Sentence 800, top 8 (app)** | **Hybrid** | **0.935** | **0.758** | **0.871** |

"Reworded" is the third of questions that share the fewest words with their source paragraph. Raw output: `evaluation/results-wordllama.json`.

## Choosing the chunk size (tuning articles, 300 questions)

| Chunks | Vector recall | Hybrid recall |
|---|---|---|
| Fixed 1,200 | 0.710 | 0.863 |
| Fixed 800 | 0.780 | 0.917 |
| Fixed 400 | 0.800 | 0.927 |
| Sentence 1,200 | 0.763 | 0.920 |
| Sentence 800 | 0.773 | 0.923 |
| Sentence 400 | 0.823 | 0.930 |

## What did not work as expected

- **Sentence splitting alone made no clear difference.** At 800 characters it scored about the same as fixed cuts. It was kept because excerpts read better and no chunk repeats another.
- **400-character chunks were not worth it.** They scored under one point higher with hybrid search but need about twice as many embedding calls.
- **Keyword search alone beat hybrid here.** Hybrid was still chosen, as a judgement and not a measured win: these questions were written while looking at the text, which favours shared words, and Titan should be stronger than the small model used. A Titan run should confirm or overturn this.

## Limits

- This measures finding the right text. It does not measure whether the final answer is correct.
- Wikipedia questions differ from real user documents.
- Hybrid search adds roughly 0.2 seconds for an account at the document limit.

## Run it

Use an isolated PostgreSQL database named `nexus_test`. **All its tables are deleted.**

```bash
pip install -r backend/requirements.txt -r evaluation/requirements.txt
export TEST_DATABASE_URL='postgresql+psycopg://USER:PASSWORD@HOST:5432/nexus_test'
python evaluation/run.py --split tune --sweep --questions 300
python evaluation/run.py --split test --questions 1000
```

To measure Titan, set AWS credentials and add `--embedder bedrock`. It makes one paid call per chunk and question, and saves results so repeats are free. For a stronger free model, `pip install fastembed` and use `--embedder fastembed`. Neither option has been run yet.

CI runs 200 tuning questions on every push and fails if recall drops below 0.85.

Dataset: Rajpurkar et al., 2016, [SQuAD](https://rajpurkar.github.io/SQuAD-explorer/), CC BY-SA 4.0. It is downloaded when needed and is not stored in this repository.
