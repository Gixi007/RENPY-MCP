# RENPY-MCP

MCP server ที่ให้ AI (Claude Code, Claude Desktop หรือ MCP client อื่น) **เปิด เล่น และเทสต์เกม Ren'Py ได้เอง**
ทั้งอ่านบทพูด เลือกตัวเลือก กรอกชื่อ กดปุ่ม ดูภาพหน้าจอ เซฟ/โหลด และไล่ทุกเส้นทางอัตโนมัติเพื่อหาฉากจบกับบั๊ก

*An MCP server that lets AI agents play and test Ren'Py visual novels: read dialogue, pick choices, take
screenshots, save/load, and automatically explore every branch to find endings and script errors.*

- ใช้ได้ทั้ง **โปรเจกต์ที่มีซอร์ส** (ต้องมี Ren'Py SDK) และ **เกมที่ build แล้ว** (ใช้ engine ในตัวเกม ไม่ต้องมี SDK)
- รองรับ Ren'Py **8.x** และ **7.x** (ทดสอบกับ 8.6.2 และ 7.8.7)
- รันแบบไม่มีจอได้บน Linux (Xvfb)
- เซฟของผู้เล่นจริงไม่โดนแตะ (แยกโฟลเดอร์เซฟให้โดยอัตโนมัติ)

ข้อมูลที่ค้นมา สถาปัตยกรรม และแผนต่อไปอยู่ใน [docs/research.md](docs/research.md)

## ติดตั้ง

ต้องมี Python 3.10 ขึ้นไป

```bash
pip install git+https://github.com/Gixi007/RENPY-MCP
```

ถ้าจะเทสต์โปรเจกต์ที่มีซอร์ส ให้ดาวน์โหลด [Ren'Py SDK](https://www.renpy.org/latest.html) แล้วตั้งค่า `RENPY_SDK` ให้ชี้ไปที่โฟลเดอร์นั้น
บน Linux ที่ไม่มีจอ ต้องติดตั้ง `xvfb` ด้วย (`apt-get install xvfb`)

### Claude Code

```bash
claude mcp add renpy --env RENPY_SDK=/path/to/renpy-8.6.2-sdk -- uvx --from git+https://github.com/Gixi007/RENPY-MCP renpy-mcp
```

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "renpy": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Gixi007/RENPY-MCP", "renpy-mcp"],
      "env": { "RENPY_SDK": "C:\\renpy-8.6.2-sdk" }
    }
  }
}
```

## วิธีใช้

พิมพ์บอก AI ได้เลย เช่น

> เปิดเกม `D:\games\MyVN` แล้วเล่นไปเรื่อยๆ เลือกตามที่คิดว่าตัวเอกน่าจะเลือก

> เทสต์เกมในโฟลเดอร์ `~/projects/myvn` ไล่ทุกเส้นทาง แล้วบอกว่ามีฉากจบอะไรบ้าง มี error ตรงไหน และ label ไหนไปไม่ถึง

ลำดับการทำงานโดยทั่วไป: `launch_game` → `get_state` → `advance` / `choose` / `enter_text` / `click_button` → …
ทุกคำสั่งที่ทำให้เกมเดินต่อจะรอจนเกมรอการตัดสินใจครั้งถัดไป แล้วตอบกลับด้วยสถานะใหม่ ซึ่ง `kind` บอกว่าเกมกำลังรออะไร:

| `kind` | หมายถึง | ทำอะไรต่อ |
|---|---|---|
| `say` | มีบทพูดบนจอ | `advance` |
| `menu` | มีตัวเลือก | `choose` |
| `input` | ให้พิมพ์ข้อความ | `enter_text` |
| `main_menu` | อยู่ที่เมนูหลัก | `start_game` หรือ `click_button` |
| `screen` | หน้าจอแบบกำหนดเอง | `list_buttons` แล้ว `click_button` |

### เครื่องมือทั้งหมด

| กลุ่ม | เครื่องมือ |
|---|---|
| ควบคุมเกม | `launch_game`, `stop_game`, `game_status` |
| มองดู | `get_state`, `screenshot`, `list_buttons`, `get_transcript` |
| เล่น | `advance`, `choose`, `enter_text`, `click_button`, `start_game`, `play_until_choice` |
| เทสต์ | `explore_branches`, `label_coverage`, `get_errors`, `jump_to_label`, `rollback`, `save_game`, `load_game`, `list_saves`, `get_variables`, `set_variable`, `dump_variables`, `eval_expression`, `exec_python`, `set_options`, `lint`, `run_testcase` |

`explore_branches` จะเซฟทุกครั้งที่เจอเมนู แล้วโหลดกลับมาลองตัวเลือกถัดไปจนครบ (depth-first)
ตัวอย่างรายงานที่ได้จากเกมทดสอบใน `tests/fixtures/testgame`:

```json
{
  "summary": "23 menus explored, 2 distinct endings, 1 distinct errors, 0 stuck spots",
  "endings": [
    {"ending_label": "ending_secret", "path": ["The library", "Open the locked door"], "times": 6},
    {"ending_label": "ending_home", "path": ["The library", "Trigger a bug"], "times": 22}
  ],
  "errors": [
    {"label": "buggy", "message": "NameError: name 'undefined_variable' is not defined",
     "path": ["The library", "Trigger a bug"], "times": 11}
  ],
  "coverage": {"unvisited": ["never_reached"], "ratio": 0.9}
}
```

### ตัวเลือกของ `launch_game`

| ตัวเลือก | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `path` | – | โฟลเดอร์เกม (ที่มี `game/`), โฟลเดอร์ `game/` เอง หรือไฟล์ที่ใช้เปิดเกม |
| `sdk_path` | `$RENPY_SDK` | ต้องใช้กับโปรเจกต์ที่มีแต่ซอร์ส ส่วนเกมที่ build แล้วใช้ engine ในตัวเกม |
| `headless` | อัตโนมัติ | รันบนจอเสมือน (Linux) ค่าเริ่มต้นคือใช้เมื่อไม่มีจอ |
| `fast` | `true` | ข้อความขึ้นทันที และไม่มี transition |
| `on_error` | `ignore` | `ignore` = บันทึก error แล้วเล่นต่อ, `screen` = แสดงหน้า error ของ Ren'Py |
| `mute` | `true` | ปิดเสียง |
| `isolate_saves` / `reset_saves` | `true` / `false` | แยกโฟลเดอร์เซฟ (และ persistent) ออกจากของผู้เล่น / ล้างโฟลเดอร์นั้นก่อนเริ่ม |

## หลักการทำงาน (สั้นๆ)

`launch_game` คัดลอกไฟล์ `zz_renpy_mcp_bridge.rpy` ไปไว้ในโฟลเดอร์ `game/` แล้วเปิดเกมพร้อมพอร์ตและ token แบบสุ่ม
bridge เปิด TCP socket ที่ `127.0.0.1` และส่งทุกคำสั่งเข้า main thread ของ Ren'Py ด้วย `renpy.invoke_in_main_thread`
เมื่อปิดเกม ไฟล์ bridge จะถูกลบออก (ถ้าไม่มี env ของ renpy-mcp ไฟล์นี้จะไม่ทำงานเลย)
รายละเอียดอยู่ใน [docs/research.md](docs/research.md)

## พัฒนา / รันเทสต์

```bash
pip install -e ".[test]"
```

```bash
RENPY_SDK=/path/to/renpy-8.6.2-sdk pytest
```

ถ้าไม่ได้ตั้งค่า `RENPY_SDK` จะรันเฉพาะ unit test ส่วน integration test ที่เปิดเกมจริงจะถูกข้าม
