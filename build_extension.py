import os
import re
import shutil
import sys
import json

# ==============================================================================
# 1. 환경 설정 (CONFIGURATION)
# ==============================================================================

# 빌드 모드별 OAuth Client ID 설정
OAUTH_CLIENT_IDS = {
    "dev": "307150378715-6k7401oof17j9gvg9dd83cvduv7n79s4.apps.googleusercontent.com",
    "prod": "307150378715-msus9lvuupid4a7et5avbhlabbml3l4s.apps.googleusercontent.com", # Server Test용
    "store": "307150378715-ll2i127glnolsup1ds1tspbdp20qbb8f.apps.googleusercontent.com" # Web Store 배포용
}

# 빌드 모드별 API 서버 주소 (공개 값).
# extension_src/config.js는 git 제외 파일이라, 운영 주소를 거기에만 두면 잘못 바뀌어도 기록이 남지 않는다
# (2026-02 도메인 정지 때 옛 IP로 바꾼 채 남아 있던 일). 그래서 빌드할 때 여기 값으로 덮어쓴다.
SERVER_URLS = {
    "dev": "http://localhost:8000",
    "prod": "https://news.young-dev.link",
    "store": "https://news.young-dev.link",
}

# 소스 및 빌드 디렉토리 설정
SRC_DIR = "extension_src"
BUILD_ROOT = "extension_build"

# manifest.json·config.js는 git 제외 파일이다(로컬에서 손댈 수 있게). 저장소만 받은 사람도 빌드할 수 있도록
# 같은 내용의 *.template.* 파일을 커밋해 두고, 로컬 파일이 없으면 템플릿을 쓴다 ([구-6]).
# 서버 주소와 OAuth client ID는 어느 쪽을 쓰든 아래에서 다시 넣으므로 결과가 같다.
def source_file(name):
    local = os.path.join(SRC_DIR, name)
    if os.path.exists(local):
        return local
    stem, ext = os.path.splitext(name)
    template = os.path.join(SRC_DIR, f"{stem}.template{ext}")
    if os.path.exists(template):
        print(f"ℹ️ {name} 파일이 없어 {os.path.basename(template)} 파일을 사용합니다.")
        return template
    print(f"❌ Error: {local}도 {template}도 없습니다.")
    sys.exit(1)

# 복사할 파일 목록 (manifest.json·config.js는 아래에서 값을 넣어 따로 만든다)
FILES_TO_COPY = [
    "popup.html",
    "popup.js",
    "content_script.js",
    "background.js",
    "icons",
    "styles.css",
    "icon16.png",
    "icon48.png",
    "icon128.png"
]

# ==============================================================================
# 2. 빌드 로직 (BUILD LOGIC)
# ==============================================================================

def build(mode):
    if mode not in OAUTH_CLIENT_IDS:
        print(f"❌ Error: Invalid mode '{mode}'. Use 'dev', 'prod', or 'store'.")
        sys.exit(1)

    print(f"🚀 Building extension for [{mode.upper()}] environment...")
    
    # 1. 빌드 폴더 준비 (기존 폴더 삭제 후 재생성)
    dest_dir = os.path.join(BUILD_ROOT, mode)
    if os.path.exists(dest_dir):
        shutil.rmtree(dest_dir)
    os.makedirs(dest_dir)

    # 2. 일반 파일 복사
    for item in FILES_TO_COPY:
        src_path = os.path.join(SRC_DIR, item)
        dest_path = os.path.join(dest_dir, item)
        
        if not os.path.exists(src_path):
            print(f"⚠️ Warning: Source file not found: {src_path}")
            continue

        if os.path.isdir(src_path):
            shutil.copytree(src_path, dest_path)
        else:
            shutil.copy2(src_path, dest_path)

    # 3. [핵심] config.js 수정 (환경 변수 주입)
    config_src = source_file("config.js")
    config_dest = os.path.join(dest_dir, "config.js")
    
    # prod나 store나 서버 주소는 실제 서버(Lightsail)를 바라봐야 함
    config_env = 'production' if mode in ['prod', 'store'] else 'development'
    
    with open(config_src, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # JS 파일 내부의 ENV 값과 그 환경의 서버 주소를 치환
    # 예: ENV: 'development' -> ENV: 'production', production: '<옛 주소>' -> production: 'https://...'
    server_url = SERVER_URLS[mode]
    new_content, n_env = re.subn(r"ENV:\s*'[a-z]+'", f"ENV: '{config_env}'", content, count=1)
    new_content, n_url = re.subn(rf"({config_env}:\s*)'[^']*'", rf"\g<1>'{server_url}'", new_content, count=1)
    if n_env != 1 or n_url != 1:
        # 형식이 바뀌어 치환이 안 되면 잘못된 주소로 조용히 빌드되지 않게 멈춘다
        print(f"❌ Error: config.js에서 ENV 또는 {config_env} 주소를 찾지 못했습니다.")
        sys.exit(1)

    with open(config_dest, 'w', encoding='utf-8') as f:
        f.write(new_content)

    print(f"✅ config.js configured for {config_env} → {server_url}")

    # 4. [핵심] manifest.json 수정 (OAuth Client ID 주입)
    # 개발용과 배포용 manifest가 따로 있다면 여기서 분기 가능하지만,
    # 보통 manifest.json 하나를 두고 ID만 바꿔치기 하는 것이 깔끔합니다.
    manifest_src = source_file("manifest.json")

    manifest_dest = os.path.join(dest_dir, "manifest.json")

    with open(manifest_src, 'r', encoding='utf-8') as f:
        manifest_data = json.load(f)

    # OAuth ID 교체 로직
    target_client_id = OAUTH_CLIENT_IDS[mode]
    
    if "oauth2" not in manifest_data:
        manifest_data["oauth2"] = {}
    
    manifest_data["oauth2"]["client_id"] = target_client_id
    
    # [중요] Store 배포용이 아니면 'key' 필드 유지 (개발 편의성)
    # Store 배포용일 때는 'key' 필드를 제거하는 것이 좋을 수도 있음 (Store가 자동으로 부여하므로)
    if mode == 'store' and 'key' in manifest_data:
        del manifest_data['key']
        print("ℹ️ Removed 'key' field for Store build.")

    with open(manifest_dest, 'w', encoding='utf-8') as f:
        json.dump(manifest_data, f, indent=2, ensure_ascii=False)

    print(f"✅ manifest.json updated with Client ID: {target_client_id[:15]}...")
    print(f"✨ Build Complete! Output directory: {dest_dir}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python build_extension.py [dev|prod|store]")
        sys.exit(1)
    
    build(sys.argv[1])