import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
import json
import random
import os
import shutil
import uuid

# [추가] OpenAI 라이브러리 임포트
from openai import OpenAI

app = FastAPI()

# ==========================================
# [중요] 여기에 OpenAI API 키를 붙여넣으세요!
# ==========================================
OPENAI_API_KEY = "sk......"  # 따옴표 안에 키 입력
client = OpenAI(api_key=OPENAI_API_KEY)

# AI의 성격 설정 (시스템 프롬프트)
AI_SYSTEM_PROMPT = """
"너는 '파이썬 메타버스'의 가이드인 '알파고'야. 여기는 FastAPI와 Phaser.js로 만들어진 세상이야. 유저는 화살표 키나 조이스틱으로 이동할 수 있어. +버튼을 누르면 사진이나 동영상을 공유할 수 있어. 질문에는 2문장 이내로 친절하게 답해줘."
"""

if not os.path.exists("static"):
    os.makedirs("static")
if not os.path.exists("uploads"):
    os.makedirs("uploads")

app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

connected_users = {}

class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        self.active_connections.remove(websocket)

    async def broadcast(self, message: dict, exclude: WebSocket = None):
        msg_json = json.dumps(message)
        for connection in self.active_connections:
            if connection != exclude:
                await connection.send_text(msg_json)

manager = ConnectionManager()

@app.get("/")
async def get():
    with open("index.html", "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())

@app.post("/upload")
async def upload_file(file: UploadFile = File(...)):
    extension = file.filename.split(".")[-1]
    new_filename = f"{uuid.uuid4()}.{extension}"
    file_location = f"uploads/{new_filename}"
    with open(file_location, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    return {"url": f"/uploads/{new_filename}"}

@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str, nickname: str = "Unknown", character: str = "male1"):
    await manager.connect(websocket)
    
    start_x = random.randint(100, 800)
    start_y = random.randint(100, 600)
    color = "0x" + "".join([random.choice("0123456789ABCDEF") for _ in range(6)])
    
    connected_users[client_id] = {
        "x": start_x, "y": start_y, "color": color, "nickname": nickname, "character": character
    }

    try:
        await websocket.send_text(json.dumps({
            "type": "current_players",
            "players": connected_users,
            "my_id": client_id
        }))
        
        await manager.broadcast({
            "type": "new_player",
            "id": client_id,
            "x": start_x,
            "y": start_y,
            "color": color,
            "nickname": nickname,
            "character": character
        }, exclude=websocket)

        while True:
            data = await websocket.receive_text()
            data_json = json.loads(data)

            if data_json["type"] == "move":
                connected_users[client_id]["x"] = data_json["x"]
                connected_users[client_id]["y"] = data_json["y"]
                await manager.broadcast({
                    "type": "player_moved",
                    "id": client_id,
                    "x": data_json["x"],
                    "y": data_json["y"]
                }, exclude=websocket)

            elif data_json["type"] == "chat":
                # 1. 일반 채팅 전송
                await manager.broadcast({
                    "type": "chat_msg",
                    "id": client_id,
                    "msg": data_json["msg"]
                })

                # [추가] 2. AI 호출 감지 (@AI)
                if "@AI" in data_json["msg"] or "@ai" in data_json["msg"]:
                    user_query = data_json["msg"].replace("@AI", "").replace("@ai", "").strip()
                    
                    try:
                        # OpenAI API 호출
                        response = client.chat.completions.create(
                            model="gpt-3.5-turbo", # 또는 gpt-4
                            messages=[
                                {"role": "system", "content": AI_SYSTEM_PROMPT},
                                {"role": "user", "content": user_query}
                            ],
                            max_tokens=150
                        )
                        ai_reply = response.choices[0].message.content

                        # AI 답변 브로드캐스트 (ID를 AI_NPC로 고정)
                        await manager.broadcast({
                            "type": "chat_msg",
                            "id": "AI_NPC", # 프론트엔드에서 미리 만들어둔 NPC ID
                            "msg": ai_reply
                        })
                    except Exception as e:
                        print(f"OpenAI Error: {e}")

            elif data_json["type"] == "chat_img": 
                await manager.broadcast({
                    "type": "chat_img_msg",
                    "id": client_id,
                    "url": data_json["url"],
                    "mediaType": data_json.get("mediaType", "img")
                })

    except WebSocketDisconnect:
        manager.disconnect(websocket)
        if client_id in connected_users:
            del connected_users[client_id]
        await manager.broadcast({"type": "player_disconnected", "id": client_id})

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)