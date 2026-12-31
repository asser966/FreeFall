"""Freefall: the window is ui.html; this file does the work."""
import hashlib, hmac, json, os, sqlite3, subprocess, sys, threading, time
import numpy, requests, sounddevice, speech_recognition, webview
from pynput import keyboard
from config import MODEL, OLLAMA

UI = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "ui.html")
db = sqlite3.connect(os.path.join(os.path.expanduser("~"), ".freefall.db"), check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, salt BLOB, hash BLOB)")
db.execute("CREATE TABLE IF NOT EXISTS msgs(user TEXT, chat TEXT, role TEXT, text TEXT)")

def digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)

class App:
    def __init__(self):
        self.windows, self.user, self.task, self.stream = [], None, None, None
        self.muted, self.speaker, self.quitting = False, None, False

    def hush(self):
        if self.speaker and self.speaker.poll() is None:
            self.speaker.kill()

    def say(self, text):
        """Read a reply aloud with the computer's own voice."""
        self.hush()
        if self.muted:
            return
        options = {}
        if sys.platform == "darwin":
            command = ["say"]
        elif sys.platform == "win32":
            command = ["powershell", "-NoProfile", "-Command",
                       "Add-Type -AssemblyName System.Speech; (New-Object System.Speech."
                       "Synthesis.SpeechSynthesizer).Speak([Console]::In.ReadToEnd())"]
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            command = ["espeak", "--stdin"]
        try:
            self.speaker = subprocess.Popen(command, stdin=subprocess.PIPE, text=True,
                                            errors="replace", **options)
            self.speaker.stdin.write(text)
            self.speaker.stdin.close()
        except OSError:
            pass  # no voice available; the text is still on screen

    def stop(self):
        self.hush()
        if self.task:
            self.task.terminate()
        for window in self.windows:
            window._cancel.set()
        if self.stream:
            self.stream.close()
            self.stream = None
            for window in self.windows:
                window._emit("mic", False)

app = App()

class Window:
    """Methods without a leading underscore can be called from ui.html."""
    def __init__(self):
        self._busy, self._cancel = False, threading.Event()
        self._chat, self._history = str(time.time_ns()), []
        self._view = webview.create_window("Freefall", UI, js_api=self, width=860, height=660)
        self._view.events.closing += self._closing
        app.windows.append(self)

    def _emit(self, kind, value=""):
        self._view.evaluate_js(f"ev({json.dumps([kind, value])})")

    def _closing(self):
        if app.quitting or (len(app.windows) > 1 and not self._busy):
            app.windows.remove(self)
            return True
        threading.Timer(0.1, self._view.minimize).start()
        return False

    def _chats(self):
        rows = db.execute("SELECT chat, text, min(rowid) FROM msgs WHERE user=? AND role='user' "
                          "GROUP BY chat ORDER BY chat DESC", (app.user,)).fetchall()
        return [(r[0], r[1][:30]) for r in rows]

    def login(self, mode, name, password):
        if app.user or mode == "guest":
            return {"chats": self._chats()}
        name = name.strip()
        if not name or len(password) < 8:
            return {"error": "Enter a name and a password of 8+ characters."}
        row = db.execute("SELECT salt, hash FROM users WHERE name=?", (name,)).fetchone()
        if mode == "up" and not row:
            salt = os.urandom(16)
            with db:
                db.execute("INSERT INTO users VALUES(?,?,?)", (name, salt, digest(password, salt)))
        elif mode == "up" or not row or not hmac.compare_digest(row[1], digest(password, row[0])):
            return {"error": "Name taken." if mode == "up" else "Wrong name or password."}
        app.user = name
        return {"chats": self._chats()}

    def new_window(self):
        Window()

    def new_chat(self):
        if not self._busy:
            self._chat, self._history = str(time.time_ns()), []

    def open_chat(self, chat):
        rows = db.execute("SELECT role, text FROM msgs WHERE user=? AND chat=? ORDER BY rowid",
                          (app.user, chat)).fetchall()
        self._chat = chat
        self._history = [{"role": r, "content": t} for r, t in rows]
        return "".join(("You" if r == "user" else "Freefall") + f"\n{t}\n\n" for r, t in rows)

    def mute(self, muted):
        app.muted = muted
        app.hush()

    def stop(self):
        app.stop()

    def quit(self):
        app.stop()
        app.quitting = True
        for window in list(app.windows):
            window._view.destroy()

    def _start(self, text):
        if self._busy:
            return False
        self._busy = True
        self._cancel.clear()
        app.hush()
        self._history.append({"role": "user", "content": text})
        self._emit("user", text)
        return True

    def _finish(self, reply):
        self._busy = False
        if not reply:
            self._history.pop()
            return self._emit("note", "No reply received.")
        self._history.append({"role": "assistant", "content": reply})
        self._emit("done")
        if app.user:
            with db:
                for m in self._history[-2:]:
                    db.execute("INSERT INTO msgs VALUES(?,?,?,?)",
                               (app.user, self._chat, m["role"], m["content"]))
            self._emit("chats", self._chats())

    def send(self, text, auto=False):
        if not self._start(text):
            return
        reply = ""
        try:
            system = {"role": "system", "content": "You are Freefall, a friendly skydiving assistant. "
                      "For gear, emergency or jump decisions, tell the user to confirm with a certified instructor."}
            body = {"model": MODEL, "messages": [system] + self._history[-19:],
                    "think": False, "options": {"num_ctx": 4096}}
            with requests.post(OLLAMA + "/api/chat", json=body, stream=True, timeout=600) as answer:
                answer.raise_for_status()
                for line in answer.iter_lines():
                    if self._cancel.is_set():
                        break
                    chunk = json.loads(line).get("message", {}).get("content", "") if line else ""
                    reply += chunk
                    if chunk:
                        self._emit("text", chunk)
        except Exception as error:
            self._emit("note", f"Is Ollama running, with {MODEL} downloaded? {error}")
        self._finish(reply)
        if not self._cancel.is_set():
            app.say(reply)

    def control(self, task, auto=False):
        if app.task or not self._start(task):
            return
        me = [] if getattr(sys, "frozen", False) else ["-u", os.path.abspath(__file__)]
        command = [sys.executable, *me, "--control", *(["--auto"] if auto else []), task]
        app.task = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace")
        for window in app.windows:
            window._view.minimize()
        floating = webview.create_window(
            "Freefall", html="<button style='width:100%;height:90vh' onclick='pywebview.api.stop()'>"
            "Stop (Ctrl+Alt+X)</button>", js_api=self, width=220, height=90, x=40, y=40, on_top=True)
        log = ""
        for line in app.task.stdout:
            log += line
            self._emit("text", line)
        app.task.wait()
        app.task = None
        floating.destroy()
        self._view.restore()
        self._finish(log or "Stopped.")

    def voice(self):
        try:
            if app.stream is None:
                app.hush()
                self._frames = []
                app.stream = sounddevice.InputStream(
                    samplerate=16000, channels=1, dtype="int16",
                    callback=lambda data, *a: self._frames.append(data.copy()))
                app.stream.start()
                app.listener = self
                return self._emit("mic", True)
            owner = app.listener
            app.stream.close()
            app.stream = None
            owner._emit("mic", False)
            audio = speech_recognition.AudioData(numpy.concatenate(owner._frames).tobytes(), 16000, 2)
            owner._emit("heard", speech_recognition.Recognizer().recognize_google(audio))
        except Exception as error:
            app.stream = None
            self._emit("note", f"Voice didn't work. {error}")

def shortcuts():
    keyboard.GlobalHotKeys({
        "<ctrl>+<alt>+<space>": lambda: threading.Thread(target=app.windows[-1].voice).start(),
        "<ctrl>+<alt>+x": app.stop}).start()

if __name__ == "__main__":
    if "--control" in sys.argv:
        sys.argv.remove("--control")
        sys.stdout = sys.stderr = open(1, "w", buffering=1, encoding="utf-8", errors="replace")
        import skydive_control
        skydive_control.main()
    else:
        Window()
        webview.start(shortcuts)
