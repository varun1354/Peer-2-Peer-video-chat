import socket
import threading
import cv2
import numpy as np
import tkinter as tk
from tkinter import simpledialog, scrolledtext
from PIL import Image, ImageTk
import time
import struct

# Ports for chat and video
TEXT_PORT = 12345
VIDEO_PORT = 12346
MAX_CHUNK_SIZE = 1200
FRAME_HEADER_SIZE = 12

class P2PVideoChat(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("P2P Video Chat Lobby & Chat")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Lobby setup
        self.room_id = simpledialog.askstring("Room ID", "Enter Room ID:", parent=self)
        if not self.room_id:
            self.destroy()
            return

        peer = simpledialog.askstring("Peer IP", "Enter peer IP to join (leave blank to wait):", parent=self)
        if peer is None:
            self.destroy()
            return
        self.peer_ip = peer.strip()

        # Networking initialization
        self.conn = None
        self.tcp_client = None
        self.peer_addr = None
        self.cap = None
        self.video_sock = None
        self.running = True

        # Video frame initialization
        self.local_frame = np.zeros((360, 480, 3), dtype=np.uint8) 
        self.remote_frame = np.zeros((360, 480, 3), dtype=np.uint8)
        self.receive_buffer = {}

        self._build_ui()
        self.after(0, self._start_network)

    def _build_ui(self):
        # Video display frame
        video_frame = tk.Frame(self)
        video_frame.pack(pady=5)
        self.local_lbl = tk.Label(video_frame, text="Local")
        self.local_lbl.pack(side=tk.LEFT, padx=5)
        self.remote_lbl = tk.Label(video_frame, text="Remote")
        self.remote_lbl.pack(side=tk.LEFT, padx=5)

        # Chat components
        chat_frame = tk.Frame(self)
        chat_frame.pack(fill=tk.BOTH, expand=True)
        self.chat_box = scrolledtext.ScrolledText(chat_frame, state='disabled', height=10)
        self.chat_box.pack(fill=tk.BOTH, expand=True)
        entry_frame = tk.Frame(chat_frame)
        entry_frame.pack(fill=tk.X)
        self.msg_entry = tk.Entry(entry_frame, state='disabled')
        self.msg_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.send_btn = tk.Button(entry_frame, text="Send", state='disabled', command=self.send_message)
        self.send_btn.pack(side=tk.LEFT)

    def _append_chat(self, msg):
        self.chat_box.config(state='normal')
        self.chat_box.insert(tk.END, msg + "\n")
        self.chat_box.see(tk.END)
        self.chat_box.config(state='disabled')

    def _start_network(self):
        # Network initialization
        if not self.peer_ip:
            threading.Thread(target=self._text_server, daemon=True).start()
            self._append_chat(f"[Lobby {self.room_id}] Waiting for peer...")
        else:
            threading.Thread(target=self._text_client, daemon=True).start()
            self.peer_addr = self.peer_ip

        # UDP video setup
        self.video_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.video_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
        self.video_sock.bind(("0.0.0.0", VIDEO_PORT))
        threading.Thread(target=self._recv_video, daemon=True).start()

        # Webcam initialization
        self.cap = cv2.VideoCapture(0)
        if self.cap.isOpened():
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            threading.Thread(target=self._send_video, daemon=True).start()
        else:
            self._append_chat("[ERROR] Webcam not found!")

        # Start GUI updates
        self.after(30, self._update_local)
        self.after(30, self._update_remote)

    def _text_server(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", TEXT_PORT))
        server.listen(1)
        conn, addr = server.accept()
        self.conn = conn
        self.peer_addr = addr[0]  # Set peer address after connection
        self._append_chat(f"[Lobby] Connected to {addr[0]}")
        self._enable_chat()
        threading.Thread(target=self._handle_recv, args=(conn,), daemon=True).start()

    def _text_client(self):
        time.sleep(0.5)  # Wait for server to initialize
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            client.connect((self.peer_ip, TEXT_PORT))
            self.tcp_client = client
            self._append_chat(f"[Lobby] Connected to {self.peer_ip}")
            self._enable_chat()
            threading.Thread(target=self._handle_recv, args=(client,), daemon=True).start()
        except Exception as e:
            self._append_chat(f"[ERROR] Connection failed: {str(e)}")

    def _enable_chat(self):
        self.msg_entry.config(state='normal')
        self.send_btn.config(state='normal')

    def send_message(self):
        msg = self.msg_entry.get().strip()
        if not msg:
            return
        try:
            target = self.conn or self.tcp_client
            if target:
                target.sendall(msg.encode())
                self._append_chat(f"[You] {msg}")
        except Exception as e:
            self._append_chat(f"[ERROR] Send failed: {str(e)}")
        self.msg_entry.delete(0, tk.END)

    def _handle_recv(self, sock):
        while self.running:
            try:
                data = sock.recv(1024)
                if not data:
                    break
                self._append_chat(f"[Peer] {data.decode()}")
            except Exception as e:
                if self.running:
                    self._append_chat(f"[ERROR] Connection lost: {str(e)}")
                break

    def _send_video(self):
        frame_counter = 0
        while self.running and self.cap.isOpened():
            try:
                if not self.peer_addr:
                    time.sleep(0.1)
                    continue

                ret, frame = self.cap.read()
                if not ret:
                    continue

                # Process frame
                frame = cv2.resize(frame, (480, 360))
                success, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 50])
                if not success:
                    continue

                data = buffer.tobytes()
                chunks = [data[i:i+MAX_CHUNK_SIZE] for i in range(0, len(data), MAX_CHUNK_SIZE)]
                
                for idx, chunk in enumerate(chunks):
                    chunk_header = struct.pack('!III', frame_counter, idx, len(chunks))
                    self.video_sock.sendto(chunk_header + chunk, (self.peer_addr, VIDEO_PORT))
                
                frame_counter += 1
                time.sleep(0.033)
            except Exception as e:
                if self.running:
                    print(f"Video send error: {str(e)}")
                time.sleep(0.1)

    def _recv_video(self):
        while self.running:
            try:
                data, _ = self.video_sock.recvfrom(MAX_CHUNK_SIZE + FRAME_HEADER_SIZE)
                if len(data) < FRAME_HEADER_SIZE:
                    continue

                frame_id, chunk_idx, total_chunks = struct.unpack('!III', data[:FRAME_HEADER_SIZE])
                chunk_data = data[FRAME_HEADER_SIZE:]

                if frame_id not in self.receive_buffer:
                    self.receive_buffer[frame_id] = {
                        'chunks': [None] * total_chunks,
                        'received': 0
                    }

                if self.receive_buffer[frame_id]['chunks'][chunk_idx] is None:
                    self.receive_buffer[frame_id]['chunks'][chunk_idx] = chunk_data
                    self.receive_buffer[frame_id]['received'] += 1

                if self.receive_buffer[frame_id]['received'] == total_chunks:
                    full_data = b''.join(self.receive_buffer[frame_id]['chunks'])
                    del self.receive_buffer[frame_id]
                    
                    arr = np.frombuffer(full_data, dtype=np.uint8)
                    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if frame is not None:
                        self.remote_frame = frame
            except Exception as e:
                if self.running:
                    print(f"Video receive error: {str(e)}")
                time.sleep(0.01)

    def _update_local(self):
        try:
            img = cv2.cvtColor(self.local_frame, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(img).resize((320, 240))
            imgtk = ImageTk.PhotoImage(image=img)
            self.local_lbl.imgtk = imgtk
            self.local_lbl.config(image=imgtk)
        except Exception as e:
            print(f"Local video error: {str(e)}")
        
        if self.running:
            self.after(30, self._update_local)

    def _update_remote(self):
        try:
            img = cv2.cvtColor(self.remote_frame, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(img).resize((320, 240))
            imgtk = ImageTk.PhotoImage(image=img)
            self.remote_lbl.imgtk = imgtk
            self.remote_lbl.config(image=imgtk)
        except Exception as e:
            print(f"Remote video error: {str(e)}")
        
        if self.running:
            self.after(30, self._update_remote)

    def _on_close(self):
        self.running = False
        if self.cap:
            self.cap.release()
        if self.video_sock:
            self.video_sock.close()
        if self.conn:
            self.conn.close()
        if self.tcp_client:
            self.tcp_client.close()
        self.destroy()

if __name__ == "__main__":
    app = P2PVideoChat()
    app.mainloop()