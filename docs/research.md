# RENPY-MCP: ข้อมูลที่ค้นมาและแนวคิดการออกแบบ

เอกสารนี้รวบรวมสิ่งที่ค้นคว้าและตัดสินใจไว้ก่อนเขียน renpy-mcp: ให้ AI (เช่น Claude) เล่นและเทสต์เกม Ren'Py ได้เองผ่าน MCP

## 1. เป้าหมาย

| ระยะ | เป้าหมาย | สถานะ |
|---|---|---|
| 1 | **เทสต์เกม**: AI เล่นเกมที่สร้างเอง ไล่ทุกทางเลือก หาฉากจบ หาบั๊ก วัด coverage ของ label | ทำแล้ว (v0.1) |
| 2 | **เล่นแบบคนเล่นจริง**: อ่านเนื้อเรื่อง ดูภาพหน้าจอ ตัดสินใจเองตามบุคลิก/เป้าหมาย | วางแนวทางไว้ (ข้อ 6) |

## 2. มีใครทำไว้แล้วบ้าง (prior art)

| โปรเจกต์ | ทำอะไร | สรุป |
|---|---|---|
| [RenForge](https://github.com/alex-jordan547/renforge-mcp) (MIT, PyPI `renforge`) | MCP + CLI + dashboard สำหรับ "สร้าง" เกม: live editor, แก้ layout, แปลภาษา, build, bridge ในเกม | ใหญ่มาก (~64k บรรทัด) เน้นงานนักพัฒนา UI เราใช้แนวคิดสถาปัตยกรรม bridge (TCP + ส่งงานเข้า main thread) แต่เขียนใหม่ทั้งหมดให้เล็กและเน้นการเล่น/เทสต์ |
| [RenPy MCP Pro](https://y1uda.itch.io/renpy-mcp) | เครื่องมือ 55-60 ตัวสำหรับ Claude: แปล, debug, ค้น docs | เชิงพาณิชย์ ปิดซอร์ส |
| ตัวอื่นใน [Glama](https://glama.ai/mcp/servers/integrations/renpy) | มีตัวที่ให้ AI อ่านบทและเลือก choice, ตัวที่สร้างเกมใหม่ทั้งเรื่อง | ยังไม่มีตัวไหนเน้น "ไล่ทุกเส้นทางเพื่อเทสต์" |
| Ren'Py เอง: [`testcase`](https://www.renpy.org/doc/html/testcases.html), `lint` | ระบบเทสต์ในตัว (สคริปต์คลิกตาม) และตัวตรวจสคริปต์ | renpy-mcp เรียกใช้ทั้งสองอย่างได้ (`lint`, `run_testcase`) |

**ข้อสรุป:** เขียนของเราเองให้เล็ก เข้าใจง่าย และเน้นการเล่น/เทสต์ ถ้าวันหลังอยากได้ความสามารถฝั่ง editor ของ RenForge ค่อยดึงมาเพิ่ม (license MIT อนุญาต แค่ต้องคงข้อความ license ไว้)

## 3. สถาปัตยกรรม

```
 AI (Claude Code / Desktop)
        │  MCP (stdio)
        ▼
 renpy-mcp  (Python: src/renpy_mcp/server.py)
   ├─ launcher.py : หาเกม/SDK, ฉีด bridge, เปิดเกม (Xvfb ถ้าไม่มีจอ), แยกโฟลเดอร์เซฟ
   ├─ client.py   : คุยกับ bridge ผ่าน TCP JSON (localhost + token)
   └─ explorer.py : เล่นอัตโนมัติจนถึง choice, ไล่ทุกเส้นทาง (DFS ด้วย save/load)
        │  TCP 127.0.0.1:<random port>, newline-delimited JSON
        ▼
 เกม Ren'Py  +  game/zz_renpy_mcp_bridge.rpy  (ฉีดชั่วคราว ลบเมื่อปิดเกม)
```

### ทำไมต้องฉีดไฟล์ `.rpy` เข้าไปในเกม
- Ren'Py โหลดทุกไฟล์ `.rpy` ในโฟลเดอร์ `game/` เอง จึงใช้ได้กับเกมที่ build แล้ว (มีแค่ `.rpyc`/`.rpa`) โดยไม่ต้องมีซอร์ส
- เกมที่ build แล้วมี engine ของตัวเองครบ จะคอมไพล์ไฟล์ของเราได้เลย ไม่ต้องมี SDK
- ไฟล์นี้จะไม่ทำงานเลยถ้าไม่มี env `RENPY_MCP_PORT` และ `RENPY_MCP_TOKEN` ถึงลืมลบไว้ก็ไม่มีผล

### กลไกภายใน Ren'Py ที่ใช้ (ตรวจกับซอร์ส 8.6.2 และทดสอบกับ 7.8.7)
| ต้องการ | ใช้ |
|---|---|
| รันโค้ดบน main thread อย่างปลอดภัย | `renpy.invoke_in_main_thread(fn)` รัน `fn` ใน interaction ปัจจุบัน **ถ้า `fn` คืนค่าที่ไม่ใช่ None interaction จะจบด้วยค่านั้น** จุดนี้สำคัญที่สุด ใช้ทั้งกดต่อบทพูด เลือก choice (คืนค่าของ `ChoiceReturn`) และตอบ `renpy.input` (คืนข้อความ) |
| รู้ว่าเกมกำลังรออะไร | `renpy.get_mode()` (say/menu/input/with/pause/screen) + `renpy.get_screen("say"/"choice"/"input"/"nvl")` + `store.main_menu` |
| บทพูดปัจจุบัน | scope ของ screen `say` (`who`, `what`) หรือ `nvl` (`dialogue`) |
| ตัวเลือก | scope ของ screen `choice` → `items` (caption, action, chosen) + `renpy.is_sensitive` |
| ปุ่มบนจอทั้งหมด | `renpy.display.focus.focus_list` (widget ที่มี `action`) + ไล่ `visit()` หาข้อความ |
| log ของเนื้อเรื่อง | `config.all_character_callbacks` (อ่าน `_last_say_who/_last_say_what`) และ `config.label_callbacks` |
| ดักจับ error | `config.exception_handler` (8.4+ ส่ง `TracebackException` ส่วนรุ่นเก่าส่ง 3 strings ซึ่งรองรับทั้งคู่) คืน True = เหมือนกด Ignore |
| ภาพหน้าจอ | `renpy.screenshot_to_bytes((w, h))` |
| เซฟ/โหลด/ย้อน | `renpy.save`, `renpy.load`, `renpy.rollback` (ส่ง exception ที่สืบทอดจาก `BaseException` ต้องปล่อยให้หลุดออกไป) |
| ตำแหน่งในสคริปต์ | `renpy.get_filename_line()` |

### หลุมพรางที่เจอระหว่างทำ
1. ใน store ของ Ren'Py ชื่อ `list`/`dict`/`set` (และ `str` ใน Ren'Py 7) ถูกแทนด้วยคลาส Revertable ต้องใช้ `builtins` ในการเช็ค `isinstance`
2. Ren'Py 7 คอมไพล์ `.rpy` แบบ `unicode_literals` บางฟังก์ชันของ Python 2 ต้องการ byte string
3. ตัวแปรระดับบนของ `init python` จะกลายเป็นตัวแปรใน store และอาจติดไปในเซฟ ต้องเก็บ socket/lock/queue ไว้ใน `sys.modules` แทน
4. load/rollback ใช้ exception ที่สืบทอดจาก `BaseException` ถ้าใช้ `except Exception` จะจับไม่ได้ และคำสั่งค้าง
5. หลังสั่งเดินเกม ต้องรอจนเกม "นิ่ง" (ไม่ใช่ `with` transition) ก่อนตอบ bridge จึงวนอ่านสถานะจนเจอ say/menu/input/screen/main_menu
6. โหมด fast: ตั้ง `_preferences.text_cps = 0` และ `transitions = 0` ทำให้ไล่ทุกเส้นทางได้เร็ว (เกมทดสอบ 23 เมนูใช้ประมาณ 6 วินาที)

## 4. เครื่องมือ MCP ที่มีตอนนี้

- **ควบคุมเกม:** `launch_game`, `stop_game`, `game_status`
- **มองดู:** `get_state`, `screenshot`, `list_buttons`, `get_transcript`
- **เล่น:** `advance`, `choose`, `enter_text`, `click_button`, `start_game`, `play_until_choice`
- **เทสต์:** `explore_branches`, `label_coverage`, `get_errors`, `jump_to_label`, `rollback`, `save_game`, `load_game`, `list_saves`, `get_variables`, `set_variable`, `dump_variables`, `eval_expression`, `exec_python`, `set_options`, `lint`, `run_testcase`

## 5. ผลการทดสอบ

- Ren'Py **8.6.2** (Python 3.12) และ **7.8.7** (Python 2.7): integration test ผ่านครบ 16/16 ทั้งสองเวอร์ชัน
- เกมตัวอย่าง *The Question* จาก SDK: เมนูหลัก ปุ่ม และไล่ทุกเส้นทางเจอฉากจบครบ 3 แบบ
- เกมทดสอบที่ **build เป็น Linux แล้ว** เปิดด้วย engine ในตัวเกม (ไม่ใช้ SDK): ไล่ทุกเส้นทางได้ และหลังปิดเกมไม่เหลือไฟล์ bridge
- ไม่มีจอ: ใช้ Xvfb + Mesa llvmpipe (เรนเดอร์ด้วย CPU) ได้

## 6. แผนต่อไป (ระยะ 2: เล่นแบบคนเล่นจริง)

- **โหมด "ผู้เล่น":** ซ่อนเครื่องมือโกง (set_variable, jump, eval) ให้ AI เห็นแค่สิ่งที่ผู้เล่นเห็น (บทพูด + ภาพ + ตัวเลือก)
- **ภาพเป็นหลัก:** ส่งภาพหน้าจอพร้อมทุก action (ตั้งค่าได้) สำหรับเกมที่เนื้อหาอยู่ในภาพ หรือใช้ imagemap
- **คลิกตามพิกัด:** รองรับ imagemap หรือ minigame ที่ไม่มีปุ่มข้อความ (ส่ง event เมาส์เข้าไปตรงๆ)
- **ความจำระยะยาว:** สรุปเนื้อเรื่องแต่ละบท และเก็บความสัมพันธ์ตัวละคร เพื่อให้ตัดสินใจต่อเนื่องในเกมยาว
- **Persona:** สั่งได้ว่าให้เล่นแบบไหน เช่น "เล่นแบบใจดี" หรือ "ตามจีบตัวละคร X"
- **เทสต์เชิงลึก:** สร้างรายงาน HTML (แผนผังเส้นทาง + ภาพของแต่ละฉากจบ), ตรวจหารูป/เสียงที่หายไป, เช็คข้อความล้นกล่อง, ตรวจทุกภาษาที่แปลไว้
- **CI:** GitHub Action ที่รัน `explore_branches` ทุก commit และ fail ถ้ามี error ใหม่หรือฉากจบหายไป
