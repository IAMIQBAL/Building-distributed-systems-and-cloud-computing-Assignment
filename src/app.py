import os
import psycopg2
from dotenv import load_dotenv
from flask import Flask, jsonify, request

load_dotenv()

app = Flask(__name__)

TABLE = "numbers"
COL = "vals"

def connect_db():
    return psycopg2.connect(os.getenv("DB_URL"))

def init_db():
    conn = connect_db()
    cur = conn.cursor()
    cur.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} ({COL} INTEGER PRIMARY KEY);")
    conn.commit()
    cur.close()
    conn.close()

@app.route("/increment", methods=["POST"])
def process_number():
    data = request.get_json()
    n = data["number"]
    conn = connect_db()
    cur = conn.cursor()

    try:
        cur.execute(f"SELECT 1 FROM {TABLE} WHERE {COL} = %s;", (n,))
        if cur.fetchone():
            print(f"Case 1 triggered: {n} already in db", flush=True)
            return jsonify(error=f"Number {n} already in db"), 400

        cur.execute(f"SELECT 1 FROM {TABLE} WHERE {COL} = %s;", (n + 1,))
        if cur.fetchone():
            print(f"Case 2 triggered: {n} ({n + 1} already processed or out of sequence)", flush=True)
            return jsonify(error=f"Number {n} already processed or out of sequence"), 400

        cur.execute(f"INSERT INTO {TABLE} ({COL}) VALUES (%s);", (n,))
        conn.commit()

        print(f"Submitted: {n} | Returned: {n + 1}", flush=True)
        return jsonify(result=n + 1), 200

    except Exception as e:
        conn.rollback()
        print(e, flush=True)
        return jsonify(error="Server side error"), 500
    finally:
        cur.close()
        conn.close()

if __name__ == "__main__":
    print("Muhammad Iqbal", flush=True)
    init_db()
    app.run(host="0.0.0.0", port=9999)
