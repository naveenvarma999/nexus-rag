# Version 4: quality and usage dashboard

Adds thumbs up/down on answers and a **Quality and usage** page. The database gains one new table, so run the migration before starting the new version:

```powershell
docker compose build
docker compose run --rm migrate
docker compose up -d
```

Running the migration twice is safe. Existing accounts, documents and history are unchanged. Questions asked before the upgrade have no measurements and cannot be rated.

To show estimated cost, add your chat model's current prices to `.env`, in US dollars per million tokens:

```dotenv
CHAT_INPUT_PRICE_PER_MILLION=
CHAT_OUTPUT_PRICE_PER_MILLION=
```
