import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
import json
import random
import os
import shutil
import uuid
import requests
from datetime import datetime, timedelta

app = FastAPI()

# ==========================================
# [설정] 영화관 API 키 (테스트용 공용키)
# ==========================================
MOVIE_API_KEY = "4c0a47ab20c4af4debfd9408acffa986" 

if not os.path.exists("static"): os.makedirs("static")
if not os.path.exists("uploads"): os.makedirs("uploads")

app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

connected_users = {}
manager = None 

# [캐시 저장소] 하루에 한 번만 호출하기 위함
cached_movie_data = None
last_fetch_date = None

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

def get_box_office():
    global cached_movie_data, last_fetch_date
    
    # 1. 어제 날짜 구하기
    yesterday = datetime.now() - timedelta(days=1)
    target_dt = yesterday.strftime("%Y%m%d")

    # 2. 캐시 확인 (오늘 이미 가져온 데이터가 있으면 재활용)
    if cached_movie_data is not None and last_fetch_date == target_dt:
        print("⚡ 캐시된 영화 데이터 사용 (API 호출 X)")
        return cached_movie_data

    # 3. API 호출 (하루 최초 1회만 실행)
    print("🌐 영화진흥위원회 API 실시간 호출 중...")
    url = f"http://www.kobis.or.kr/kobisopenapi/webservice/rest/boxoffice/searchDailyBoxOfficeList.json?key={MOVIE_API_KEY}&targetDt={target_dt}"
    
    try:
        res = requests.get(url)
        data = res.json()
        daily_list = data['boxOfficeResult']['dailyBoxOfficeList']
        
        top10 = []
        for movie in daily_list[:10]: # 10위까지 가져오기
            top10.append({ 
                "rank": movie['rank'], 
                "title": movie['movieNm'], 
                "audiCnt": f"{int(movie['audiCnt']):,}명" 
            })
        
        # 캐시에 저장
        cached_movie_data = top10
        last_fetch_date = target_dt
        return top10
    except Exception as e:
        print(f"API 에러: {e}")
        # 에러 발생 시 캐시된 옛날 데이터라도 있으면 반환
        if cached_movie_data: return cached_movie_data
        return [{"rank": "!", "title": "데이터 통신 오류", "audiCnt": "-"}]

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
    
    start_x, start_y = random.randint(100, 800), random.randint(100, 600)
    color = "0x" + "".join([random.choice("0123456789ABCDEF") for _ in range(6)])
    
    connected_users[client_id] = {"x": start_x, "y": start_y, "color": color, "nickname": nickname, "character": character}

    try:
        await websocket.send_text(json.dumps({"type": "current_players", "players": connected_users, "my_id": client_id}))
        await manager.broadcast({"type": "new_player", "id": client_id, "x": start_x, "y": start_y, "color": color, "nickname": nickname, "character": character}, exclude=websocket)

        while True:
            data = await websocket.receive_text()
            data_json = json.loads(data)

            if data_json["type"] == "move":
                connected_users[client_id]["x"] = data_json["x"]
                connected_users[client_id]["y"] = data_json["y"]
                await manager.broadcast({"type": "player_moved", "id": client_id, "x": data_json["x"], "y": data_json["y"]}, exclude=websocket)

            elif data_json["type"] == "chat":
                await manager.broadcast({"type": "chat_msg", "id": client_id, "msg": data_json["msg"]})

            elif data_json["type"] == "chat_img": 
                await manager.broadcast({"type": "chat_img_msg", "id": client_id, "url": data_json["url"], "mediaType": data_json.get("mediaType", "img")})
            
            elif data_json["type"] == "req_movie_data":
                movie_data = get_box_office()
                await websocket.send_text(json.dumps({"type": "res_movie_data", "data": movie_data}))

    except WebSocketDisconnect:
        manager.disconnect(websocket)
        if client_id in connected_users: del connected_users[client_id]
        await manager.broadcast({"type": "player_disconnected", "id": client_id})

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)