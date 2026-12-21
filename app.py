#!/usr/bin/env python3
"""חידון כיתה חי — שרת stdlib בלבד, בלי תלויות חיצוניות.

הרצה:  python3 app.py            (ברירת מחדל פורט 8000)
       PORT=9000 python3 app.py
"""
import json, os, random, secrets, string, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

BASE = Path(__file__).parent
QUIZZES = {q["id"]: q for q in json.loads((BASE / "quizzes.json").read_text(encoding="utf-8"))["quizzes"]}
ROOMS = {}
LOCK = threading.Lock()
ROOM_TTL = 6 * 3600


def new_code():
    while True:
        code = "".join(random.choices(string.digits, k=6))
        if code not in ROOMS:
            return code


def cleanup():
    now = time.time()
    for code in [c for c, r in ROOMS.items() if now - r["created"] > ROOM_TTL]:
        del ROOMS[code]


def leaderboard(room):
    rows = sorted(room["players"].values(), key=lambda p: (-p["score"], p["joined"]))
    return [{"name": p["name"], "team": p["team"], "score": p["score"],
             "correct": p["correct_count"]} for p in rows]


def public_state(room, player_id=None, is_host=False):
    quiz = QUIZZES[room["quiz_id"]]
    now = time.time()
    # סגירת שאלה אוטומטית כשהטיימר נגמר
    if room["phase"] == "question" and now >= room["question_ends"]:
        room["phase"] = "reveal"
    state = {
        "code": room["code"], "phase": room["phase"],
        "quiz_title": quiz["title"], "total_questions": len(quiz["questions"]),
        "question_index": room["q_index"],
        "players": [{"name": p["name"], "team": p["team"]} for p in room["players"].values()],
        "leaderboard": leaderboard(room),
        "answered_count": len(room["answers"].get(room["q_index"], {})),
        "server_now": now,
    }
    if room["phase"] in ("question", "reveal") and 0 <= room["q_index"] < len(quiz["questions"]):
        q = quiz["questions"][room["q_index"]]
        state["question"] = {"q": q["q"], "choices": q["choices"]}
        state["question_ends"] = room["question_ends"]
        state["seconds"] = quiz["seconds_per_question"]
        if room["phase"] == "reveal":
            state["correct"] = q["correct"]
            state["explain"] = q["explain"]
            counts = [0] * len(q["choices"])
            for a in room["answers"].get(room["q_index"], {}).values():
                counts[a["choice"]] += 1
            state["choice_counts"] = counts
    if player_id and player_id in room["players"]:
        p = room["players"][player_id]
        state["me"] = {"name": p["name"], "team": p["team"], "score": p["score"]}
        ans = room["answers"].get(room["q_index"], {}).get(player_id)
        state["my_answer"] = ans["choice"] if ans else None
        if room["phase"] == "reveal" and ans:
            state["my_points"] = ans["points"]
    if room["phase"] == "finished":
        state["winner"] = state["leaderboard"][0] if state["leaderboard"] else None
        if is_host:
            state["summary"] = build_summary(room)
    return state


def build_summary(room):
    quiz = QUIZZES[room["quiz_id"]]
    per_question = []
    for i, q in enumerate(quiz["questions"]):
        answers = room["answers"].get(i, {})
        wrong = [room["players"][pid]["name"] for pid, a in answers.items()
                 if a["choice"] != q["correct"] and pid in room["players"]]
        right = sum(1 for a in answers.values() if a["choice"] == q["correct"])
        per_question.append({"index": i + 1, "q": q["q"], "correct_answer": q["choices"][q["correct"]],
                             "answered": len(answers), "right": right, "wrong_names": wrong})
    return {"per_question": per_question,
            "players": [{"name": p["name"], "team": p["team"], "score": p["score"],
                         "correct": p["correct_count"]} for p in
                        sorted(room["players"].values(), key=lambda x: -x["score"])]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            html = (BASE / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return
        if u.path == "/api/quizzes":
            return self.send_json({"quizzes": [
                {"id": q["id"], "title": q["title"], "subtitle": q["subtitle"],
                 "description": q["description"], "count": len(q["questions"])}
                for q in QUIZZES.values()]})
        if u.path == "/health":
            return self.send_json({"ok": True})
        parts = u.path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "rooms"] and parts[3] == "state":
            qs = parse_qs(u.query)
            with LOCK:
                room = ROOMS.get(parts[2])
                if not room:
                    return self.send_json({"error": "החדר לא נמצא. בדקו את הקוד."}, 404)
                is_host = qs.get("host_token", [""])[0] == room["host_token"]
                return self.send_json(public_state(room, qs.get("player_id", [None])[0], is_host))
        return self.send_json({"error": "לא נמצא"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        data = self.body_json()
        parts = u.path.strip("/").split("/")
        with LOCK:
            cleanup()
            if u.path == "/api/rooms":
                quiz_id = data.get("quiz_id")
                if quiz_id not in QUIZZES:
                    return self.send_json({"error": "חידון לא מוכר"}, 400)
                code = new_code()
                ROOMS[code] = {"code": code, "quiz_id": quiz_id, "host_token": secrets.token_hex(8),
                               "phase": "lobby", "q_index": -1, "question_ends": 0,
                               "players": {}, "answers": {}, "created": time.time()}
                return self.send_json({"code": code, "host_token": ROOMS[code]["host_token"]})
            if len(parts) == 4 and parts[:2] == ["api", "rooms"]:
                room = ROOMS.get(parts[2])
                if not room:
                    return self.send_json({"error": "החדר לא נמצא. בדקו את הקוד."}, 404)
                action = parts[3]
                quiz = QUIZZES[room["quiz_id"]]
                if action == "join":
                    name = str(data.get("name", "")).strip()[:30]
                    team = str(data.get("team", "")).strip()[:30]
                    if not name:
                        return self.send_json({"error": "צריך להזין שם"}, 400)
                    if room["phase"] == "finished":
                        return self.send_json({"error": "החידון כבר הסתיים"}, 400)
                    pid = secrets.token_hex(6)
                    room["players"][pid] = {"name": name, "team": team, "score": 0,
                                            "correct_count": 0, "joined": time.time()}
                    return self.send_json({"player_id": pid, "state": public_state(room, pid)})
                if action == "answer":
                    pid = data.get("player_id")
                    choice = data.get("choice")
                    if room["phase"] != "question" or time.time() >= room["question_ends"]:
                        return self.send_json({"error": "השאלה כבר נסגרה"}, 400)
                    if pid not in room["players"]:
                        return self.send_json({"error": "שחקן לא מוכר"}, 400)
                    q = quiz["questions"][room["q_index"]]
                    if not isinstance(choice, int) or not (0 <= choice < len(q["choices"])):
                        return self.send_json({"error": "תשובה לא תקינה"}, 400)
                    answers = room["answers"].setdefault(room["q_index"], {})
                    if pid in answers:
                        return self.send_json({"error": "כבר ענית על השאלה הזו"}, 400)
                    remaining = max(0.0, room["question_ends"] - time.time())
                    points = 0
                    if choice == q["correct"]:
                        points = 500 + round(500 * remaining / quiz["seconds_per_question"])
                        room["players"][pid]["score"] += points
                        room["players"][pid]["correct_count"] += 1
                    answers[pid] = {"choice": choice, "points": points, "at": time.time()}
                    if len(answers) >= len(room["players"]) and room["players"]:
                        room["phase"] = "reveal"
                    return self.send_json({"ok": True, "state": public_state(room, pid)})
                # פעולות מורה
                if data.get("host_token") != room["host_token"]:
                    return self.send_json({"error": "רק המורה יכול לעשות את זה"}, 403)
                if action == "start":
                    if room["phase"] != "lobby":
                        return self.send_json({"error": "החידון כבר התחיל"}, 400)
                    room["q_index"] = 0
                    room["phase"] = "question"
                    room["question_ends"] = time.time() + quiz["seconds_per_question"]
                    return self.send_json({"state": public_state(room, is_host=True)})
                if action == "reveal":
                    if room["phase"] == "question":
                        room["phase"] = "reveal"
                    return self.send_json({"state": public_state(room, is_host=True)})
                if action == "next":
                    if room["phase"] not in ("reveal", "question"):
                        return self.send_json({"error": "אי אפשר להתקדם עכשיו"}, 400)
                    if room["q_index"] + 1 >= len(quiz["questions"]):
                        room["phase"] = "finished"
                    else:
                        room["q_index"] += 1
                        room["phase"] = "question"
                        room["question_ends"] = time.time() + quiz["seconds_per_question"]
                    return self.send_json({"state": public_state(room, is_host=True)})
                if action == "finish":
                    room["phase"] = "finished"
                    return self.send_json({"state": public_state(room, is_host=True)})
        return self.send_json({"error": "לא נמצא"}, 404)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"חידון כיתה חי רץ על http://0.0.0.0:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
