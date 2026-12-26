
# start python server and react ui

cd /Users/dc/geha/table_reviewer
../chatbot/.venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port 8700 --reload --reload-dir server


cd /Users/dc/geha/table_reviewer/ui
npm run dev


