#!/usr/bin/env python3
"""סימולציית end-to-end: מורה + 3 תלמידים משחקים חידון מלא."""
import json, sys, urllib.request, urllib.error

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8123"


def call(path, body=None):
    req = urllib.request.Request(BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main():
    s, d = call("/api/quizzes"); assert s == 200 and len(d["quizzes"]) == 9, d
    assert all(q["count"] >= 15 for q in d["quizzes"])
    s, room = call("/api/rooms", {"quiz_id": "declaration"}); assert s == 200, room
    code, token = room["code"], room["host_token"]
    assert len(code) == 6 and code.isdigit()

    # קוד שגוי נדחה
    s, _ = call("/api/rooms/000000/join", {"name": "בדיקה"})
    assert s in (400, 404), s

    players = []
    for name, team in [("נועה", "אדומים"), ("איתי", "כחולים"), ("מאיה", "אדומים")]:
        s, d = call(f"/api/rooms/{code}/join", {"name": name, "team": team})
        assert s == 200, d
        players.append(d["player_id"])

    # תלמיד לא יכול להתחיל
    s, _ = call(f"/api/rooms/{code}/start", {"host_token": "wrong"})
    assert s == 403, s

    s, d = call(f"/api/rooms/{code}/start", {"host_token": token}); assert s == 200
    quizzes = json.load(open("quizzes.json", encoding="utf-8"))["quizzes"]
    questions = [q for q in quizzes if q["id"] == "declaration"][0]["questions"]

    for i, q in enumerate(questions):
        s, st = call(f"/api/rooms/{code}/state?host_token={token}")
        assert st["phase"] == "question" and st["question_index"] == i, st
        assert "correct" not in st, "התשובה הנכונה דלפה לפני החשיפה!"
        # נועה ומאיה עונות נכון, איתי טועה
        for pid, choice in [(players[0], q["correct"]), (players[2], q["correct"]),
                            (players[1], (q["correct"] + 1) % 4)]:
            s, d = call(f"/api/rooms/{code}/answer", {"player_id": pid, "choice": choice})
            assert s == 200, d
        # תשובה כפולה / אחרי סגירה נדחית
        s, _ = call(f"/api/rooms/{code}/answer", {"player_id": players[0], "choice": 0})
        assert s == 400, s
        s, st = call(f"/api/rooms/{code}/state?player_id={players[0]}")
        assert st["phase"] == "reveal" and st["correct"] == q["correct"], st
        assert st["my_points"] >= 500, st
        assert sum(st["choice_counts"]) == 3
        s, d = call(f"/api/rooms/{code}/next", {"host_token": token}); assert s == 200

    s, st = call(f"/api/rooms/{code}/state?host_token={token}")
    assert st["phase"] == "finished", st
    assert st["winner"]["name"] in ("נועה", "מאיה"), st["winner"]
    lb = {p["name"]: p for p in st["leaderboard"]}
    assert lb["איתי"]["score"] == 0 and lb["נועה"]["correct"] == len(questions)
    assert len(st["summary"]["per_question"]) == len(questions)
    assert all(q["wrong_names"] == ["איתי"] for q in st["summary"]["per_question"])
    print(f"OK: חדר {code}, {len(questions)} שאלות, מנצח/ת {st['winner']['name']} "
          f"({st['winner']['score']} נק'), לוח: {[(p['name'], p['score']) for p in st['leaderboard']]}")


if __name__ == "__main__":
    main()
