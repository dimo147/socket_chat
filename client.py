import socket
import threading
import json
import argparse

current_room = None
current_dm = None

def send_json(sock, obj):
    sock.sendall((json.dumps(obj, ensure_ascii=False) + '\n').encode('utf-8'))

def recv_loop(sock):
    buffer = b''
    global current_room, current_dm
    while True:
        try:
            chunk = sock.recv(4096)
            if not chunk:
                print('\n[Disconnected]')
                break
            buffer += chunk
            while b'\n' in buffer:
                line, buffer = buffer.split(b'\n', 1)
                obj = json.loads(line.decode('utf-8'))
                t = obj.get('type')
                if t == 'room_message':
                    print(f"\n[{obj['room_id']}] {obj['from']}: {obj['text']}")
                elif t == 'dm':
                    print(f"\n[DM from {obj['from']}] {obj['text']}")
                elif t == 'dm_history':
                    current_dm = obj['with']
                    print(f"\n--- DM History with {current_dm} ---")
                    for m in obj['messages']:
                        print(f"{m['from']}: {m['text']}")
                elif t == 'room_history':
                    current_room = obj['room_id']
                    print(f"\n--- Room History {current_room} ---")
                    for m in obj['messages']:
                        print(f"{m['from']}: {m['text']}")
                elif t == 'dm_sent':
                    pass
                else:
                    print('\n', obj)
        except:
            break

def repl(sock):
    global current_room, current_dm
    print("Commands: register u p | login u p | create_room id pass | join_room id pass | dm user | list_rooms | list_users | logout")
    while True:
        line = input('> ')
        if not line:
            continue
        parts = line.split()
        cmd = parts[0]
        if cmd == 'register' and len(parts)>=3:
            send_json(sock, {'action':'register','username':parts[1],'password':parts[2]})
        elif cmd == 'login' and len(parts)>=3:
            send_json(sock, {'action':'login','username':parts[1],'password':parts[2]})
        elif cmd == 'create_room' and len(parts)>=3:
            send_json(sock, {'action':'create_room','room_id':parts[1],'password':parts[2]})
        elif cmd == 'join_room' and len(parts)>=3:
            send_json(sock, {'action':'join_room','room_id':parts[1],'password':parts[2]})
        elif cmd == 'dm' and len(parts)>=2:
            send_json(sock, {'action':'start_dm','to':parts[1]})
        elif cmd == 'list_rooms':
            send_json(sock, {'action':'list_rooms'})
        elif cmd == 'list_users':
            send_json(sock, {'action':'list_users'})
        elif cmd == 'logout':
            send_json(sock, {'action':'logout'})
            break
        else:
            # Normal message
            send_json(sock, {'action':'send_message','text':line})

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=9009)
    args = parser.parse_args()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.connect((args.host,args.port))
    threading.Thread(target=recv_loop,args=(sock,),daemon=True).start()
    repl(sock)

if __name__=='__main__':
    main()
