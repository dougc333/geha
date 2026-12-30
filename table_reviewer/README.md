
# start python server and react ui

cd /Users/dc/geha/table_reviewer
../chatbot/.venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port 8700 --reload --reload-dir server


cd /Users/dc/geha/table_reviewer/ui
npm run dev


# fixed chats for the website (no AI model, free)

The chats are in `chatbot/fixed_chats/chats.json`: each request, the tools used and the reply. After changing them, record again:

```
cd /Users/dc/geha/table_reviewer
.venv/bin/python -m chatbot.fixed_chats.record
```

See the website on this Mac:

```
cd agent_ui
npm run dev:vercel        # http://localhost:5177
```

It is published on GitHub Pages at https://dougc333.github.io/geha/enrollment-agent/ by `.github/workflows/pages.yml`, when this folder changes on `main`.

The State Machine tab in the chatbot app draws the enrollment rules. `chatbot/states.py` works the graph out from the code, so there is nothing to draw by hand.
