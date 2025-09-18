#!/usr/bin/env python3
import socket
import threading
import json
import sqlite3
import traceback
from typing import Dict, Tuple

HOST = '127.0.0.1'
PORT = 9009

DB_FILE = 'chat.db'

# Helpers for JSON-over-TCP (newline-delimited)

def recv_json(conn):
    buffer = b''
    while True:
        chunk = conn.recv(4096)
        if not chunk:
            return None
        buffer += chunk
        if b'\n' in buffer:
            line, rest = buffer.split(b'\n', 1)
            try:
                return json.loads(line.decode('utf-8'))
            except Exception:
                return None


def send_json(conn, obj):
    data = (json.dumps(obj, ensure_ascii=False) + '\n').encode('utf-8')
    conn.sendall(data)


class ChatServer:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.connections = {}  # username -> (conn, addr)
        self.lock = threading.Lock()
        self.init_db()

    def init_db(self):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('''CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password TEXT
        )''')
        cur.execute('''CREATE TABLE IF NOT EXISTS rooms (
            room_id TEXT PRIMARY KEY,
            password TEXT,
            owner TEXT
        )''')
        cur.execute('''CREATE TABLE IF NOT EXISTS memberships (
            room_id TEXT,
            username TEXT,
            PRIMARY KEY (room_id, username)
        )''')
        cur.execute('''CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id TEXT,
            from_user TEXT,
            text TEXT,
            ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        cur.execute('''CREATE TABLE IF NOT EXISTS dms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_user TEXT,
            to_user TEXT,
            text TEXT,
            ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        conn.commit()
        conn.close()

    def start(self):
        self.sock.bind((self.host, self.port))
        self.sock.listen(50)
        print(f"Server listening on {self.host}:{self.port}")
        try:
            while True:
                conn, addr = self.sock.accept()
                t = threading.Thread(target=self.handle_client, args=(conn, addr), daemon=True)
                t.start()
        except KeyboardInterrupt:
            print('Shutting down server')
            self.sock.close()

    def handle_client(self, conn: socket.socket, addr: Tuple[str, int]):
        username = None
        active_room = None
        active_dm = None
        try:
            while True:
                data = recv_json(conn)
                if data is None:
                    break
                action = data.get('action')
                if action == 'register':
                    usr = data.get('username')
                    pwd = data.get('password')
                    ok, msg = self.register_user(usr, pwd)
                    send_json(conn, {'type': 'register_result', 'ok': ok, 'msg': msg})
                elif action == 'login':
                    usr = data.get('username')
                    pwd = data.get('password')
                    ok, msg = self.login_user(usr, pwd)
                    if ok:
                        username = usr
                        with self.lock:
                            self.connections[username] = (conn, addr)
                    send_json(conn, {'type': 'login_result', 'ok': ok, 'msg': msg})
                elif action == 'create_room':
                    if not username:
                        continue
                    room_id = data.get('room_id')
                    pwd = data.get('password')
                    ok, msg = self.create_room(room_id, pwd, username)
                    send_json(conn, {'type': 'create_room_result', 'ok': ok, 'msg': msg})
                elif action == 'join_room':
                    if not username:
                        continue
                    room_id = data.get('room_id')
                    pwd = data.get('password')
                    ok, msg = self.join_room(room_id, username, pwd)
                    if ok:
                        active_room = room_id
                        active_dm = None
                        history = self.get_room_history(room_id)
                        send_json(conn, {'type': 'room_history', 'room_id': room_id, 'messages': history})
                    send_json(conn, {'type': 'join_room_result', 'ok': ok, 'msg': msg})
                elif action == 'send_room':
                    if not username or not active_room:
                        continue
                    text = data.get('text')
                    self.handle_room_message(active_room, username, text)
                elif action == 'dm':
                    if not username:
                        continue
                    to = data.get('to')
                    text = data.get('text')
                    self.handle_dm(username, to, text)
                elif action == 'start_dm':
                    if not username:
                        continue
                    partner = data.get('to')
                    active_room = None
                    active_dm = partner
                    history = self.get_dm_history(username, partner)
                    send_json(conn, {'type': 'dm_history', 'with': partner, 'messages': history})
                elif action == 'send_message':
                    text = data.get('text')
                    if active_room:
                        self.handle_room_message(active_room, username, text)
                    elif active_dm:
                        self.handle_dm(username, active_dm, text)
                elif action == 'list_rooms':
                    rows = self.list_rooms()
                    send_json(conn, {'type': 'rooms_list', 'rooms': rows})
                elif action == 'list_users':
                    rows = self.list_users()
                    send_json(conn, {'type': 'users_list', 'users': rows})
                elif action == 'logout':
                    send_json(conn, {'type': 'logged_out'})
                    break
        except Exception as e:
            traceback.print_exc()
        finally:
            if username:
                with self.lock:
                    if username in self.connections:
                        del self.connections[username]
            try:
                conn.close()
            except Exception:
                pass

    # Database operations
    def register_user(self, username, password):
        if not username or not password:
            return False, 'username and password required'
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        try:
            cur.execute('INSERT INTO users(username, password) VALUES (?, ?)', (username, password))
            conn.commit()
            return True, 'registered'
        except sqlite3.IntegrityError:
            return False, 'username already exists'
        finally:
            conn.close()

    def login_user(self, username, password):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('SELECT password FROM users WHERE username = ?', (username,))
        row = cur.fetchone()
        conn.close()
        if not row:
            return False, 'no such user'
        if row[0] != password:
            return False, 'wrong password'
        return True, 'ok'

    def create_room(self, room_id, password, owner):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        try:
            cur.execute('INSERT INTO rooms(room_id, password, owner) VALUES (?, ?, ?)', (room_id, password, owner))
            cur.execute('INSERT OR IGNORE INTO memberships(room_id, username) VALUES (?, ?)', (room_id, owner))
            conn.commit()
            return True, 'room created'
        except sqlite3.IntegrityError:
            return False, 'room already exists'
        finally:
            conn.close()

    def join_room(self, room_id, username, password):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('SELECT password FROM rooms WHERE room_id = ?', (room_id,))
        row = cur.fetchone()
        if not row:
            conn.close()
            return False, 'room does not exist'
        stored = row[0]
        if stored and stored != password:
            conn.close()
            return False, 'wrong room password'
        cur.execute('INSERT OR IGNORE INTO memberships(room_id, username) VALUES (?, ?)', (room_id, username))
        conn.commit()
        conn.close()
        return True, 'joined'

    def list_rooms(self):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('SELECT room_id, owner FROM rooms')
        rows = cur.fetchall()
        conn.close()
        return [{'room_id': r[0], 'owner': r[1]} for r in rows]

    def list_users(self):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('SELECT username FROM users')
        rows = cur.fetchall()
        conn.close()
        return [r[0] for r in rows]

    def get_room_history(self, room_id, limit=30):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('SELECT from_user, text FROM messages WHERE room_id = ? ORDER BY id DESC LIMIT ?', (room_id, limit))
        rows = cur.fetchall()
        conn.close()
        return [{'from': r[0], 'text': r[1]} for r in reversed(rows)]

    def get_dm_history(self, u1, u2, limit=30):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('''SELECT from_user, text FROM dms
                       WHERE (from_user = ? AND to_user = ?) OR (from_user = ? AND to_user = ?)
                       ORDER BY id DESC LIMIT ?''', (u1,u2,u2,u1,limit))
        rows = cur.fetchall()
        conn.close()
        return [{'from': r[0], 'text': r[1]} for r in reversed(rows)]

    # Messaging
    def handle_room_message(self, room_id, from_user, text):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('INSERT INTO messages(room_id, from_user, text) VALUES (?, ?, ?)', (room_id, from_user, text))
        conn.commit()
        cur.execute('SELECT username FROM memberships WHERE room_id = ?', (room_id,))
        rows = cur.fetchall()
        conn.close()
        members = [r[0] for r in rows]
        payload = {'type': 'room_message', 'room_id': room_id, 'from': from_user, 'text': text}
        with self.lock:
            for m in members:
                if m in self.connections:
                    conn_socket, _ = self.connections[m]
                    try:
                        send_json(conn_socket, payload)
                    except:
                        pass

    def handle_dm(self, from_user, to_user, text):
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute('INSERT INTO dms(from_user, to_user, text) VALUES (?, ?, ?)', (from_user, to_user, text))
        conn.commit()
        conn.close()
        payload = {'type': 'dm', 'from': from_user, 'text': text}
        with self.lock:
            if to_user in self.connections:
                try:
                    send_json(self.connections[to_user][0], payload)
                except:
                    pass
            if from_user in self.connections:
                send_json(self.connections[from_user][0], {'type': 'dm_sent', 'to': to_user, 'ok': True})


if __name__ == '__main__':
    ChatServer(HOST, PORT).start()

