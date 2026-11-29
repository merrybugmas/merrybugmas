import math
import argparse
import json
import os
from pathlib import Path
import select
import sys
import time

from .session import Session

# 공통 렌더러는 수정 없이 불러오기
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import xmas_market as ui

ROOT = Path(__file__).resolve().parents[1]


# 영상에서도 알아볼 수 있게 따로 그린 큰 엘프. 빨간 방울 모자와 초록 옷
# 화면의 글자 한 칸이 위아래 두 점이라 모양을 두 줄씩 같게 그려야 칸 안에 가로선이 생기지 않음
ELF_ROWS = ["....R....", "...GGG...", "..GGGGG..", "..SSSSS..", "..SkSkS..", ".GGGGGGG.", "SGGGGGGGS", ".GGGGGGG.", "..kk.kk.."]
ELF_BIG = [row for row in ELF_ROWS for _ in range(2)]
# 걸을 때 번갈아 보여 줄 다리 모양
ELF_STEP = [".kk...kk.", ".kk...kk."]
ELF_BIG_PAL = {"R": 196, "G": 34, "S": 223, "k": 16}
# 폭죽이 터지는 자리. 화면 너비와 높이에 대한 비율로 위아래 좌우에 고르게 배치
FIREWORK_SPOTS = [(0.1, 0.15), (0.36, 0.55), (0.62, 0.2), (0.88, 0.65), (0.22, 0.85), (0.5, 0.4), (0.76, 0.9), (0.93, 0.3)]
# 좌우에 세우는 병정. 엘프처럼 두 줄씩 같게 그려 글자 칸 안에 가로선이 생기지 않게 함
SOLDIER_ROWS = [".KKKKK.", ".YYYYY.", ".SkSkS.", ".WWWWW.", "SRRYRRS", ".RRYRR.", ".BB.BB."]
SOLDIER_BIG = [row for row in SOLDIER_ROWS for _ in range(2)]
# 고객도 두 줄씩 같게 그려 글자 칸 안에 가로선이 생기지 않게 함. 얼굴과 옷과 다리
VISITOR_BIG = [row for row in (".S.", "CCC", "P.P") for _ in range(2)]
# 걸을 때 번갈아 보여 줄 모은 다리
VISITOR_BIG_STEP = VISITOR_BIG[:4] + [".P.", ".P."]
# 엘프 머리 위 말풍선에 단계마다 보여 줄 말
ELF_SAYS = {'analyzing': '원인 찾는 중', 'modifying': '고치는 중', 'restarting': '서버 다시 켜는 중', 'testing': '시험하는 중',
            'comparing': '전후 비교 중', 'finished': '수정 완료', 'celebrating': 'PR 등록!', 'failed': '다시 확인 필요'}


class TrafficWorld(ui.World):
    # 기존 픽셀 자원으로 트래픽 전용 화면 준비
    def __init__(self, session):
        super().__init__()
        self.experiment = session
        self.auto = False
        self.start_stage(0, 'traffic')
        self.elf.state = 'idle'

    # 공통 화면의 데이터 출처 설명
    def source_note(self):
        return '트래픽 = FastAPI 실험의 실제 요청 상태'

    # 실제 요청과 장식 애니메이션만 갱신
    def update(self, dt):
        self.t += dt
        self.experiment.update(self, dt, ui)

    # 트리 양쪽에 같은 크기의 상점과 병정 공간 배치
    def layout(self, width, height):
        resized = (width, height) != (self.w, self.sh)
        super().layout(width, height)
        if height >= 25:
            self.gpx = min(self.gpx, max(6, (self.bottom - 42) // 2 * 2))
        # 눈은 셋 중 둘을, 별은 절반을 남겨 하늘이 지저분하지 않으면서 고르게 날리게 함
        # 공통 화면은 크기가 바뀔 때만 눈을 새로 만들므로 그때만 솎아 냄. 매번 솎으면 눈이 금방 사라짐
        if resized:
            self.snow, self.stars = [f for i, f in enumerate(self.snow) if i % 3], self.stars[::2]
        self.tree_cx = (width - 1) // 2
        self.gate_x = self.tree_cx + 2
        # 안내소를 글자 칸에 맞춰 그리도록 짝수 줄에서 시작
        self.guide_top = max(0, self.bottom - 32) // 2 * 2
        self.guide_front = (self.tree_cx - 1, min(self.bottom - 5, self.guide_top + 15))
        self.entrance = (self.guide_front[0], self.bottom + 6)
        self.queue_gap = 7
        self.qpts = [self.guide_front, self.entrance]
        self.qvis = self.bottom - self.guide_front[1] + 1
        self.qcap = int(self.qvis // self.queue_gap)
        self.booths = []
        self.shop_categories = []
        pairs = [('COOKIES', 'COCOA', ('cookie',), ('hot_choco',)),
                 ('GIFTS', 'TOY', ('gift',), ('toy',)),
                 ('ORNAMENTS', 'SANTA', ('ornament',), ('gift',)),
                 ('BAKES', 'DOLLS', ('cookie',), ('toy',))]
        for index, (left_name, right_name, left_categories, right_categories) in enumerate(pairs):
            left = (width - 9) // 2 - 14 - index * 14
            if left < 11:
                break
            for side, (x, name, categories) in enumerate(((left, left_name, left_categories),
                                                         (width - 9 - left, right_name, right_categories))):
                self.booths.append((x, name, ui.BOOTH_STRIPES[(index + side) % len(ui.BOOTH_STRIPES)]))
                self.shop_categories.append(categories)
        if len(self.booths) < 6:
            self.shop_categories[0] += ('ornament', 'gift', 'toy')
            x, _, stripes = self.booths[0]
            self.booths[0] = (x, 'GOODS', stripes)
            self.shop_categories[1] += ('cookie',)

    # 안내소 바로 아래에서 위로 이어지는 대기줄 위치 계산
    def qpos(self, distance):
        return self.guide_front[0], self.guide_front[1] + distance

    # 요청 상품 종류에 맞는 상점 앞 안내 위치 계산
    def shop_target(self, category, request_id=''):
        matches = [i for i, categories in enumerate(self.shop_categories) if category in categories] or [0]
        index = matches[sum(request_id.encode()) % len(matches)]
        return self.booths[index][0] + 3, self.gpx + 6

    # 달은 물음표처럼 보이지 않도록 둥근 모양으로 표시
    def draw(self, view='traffic'):
        # 눈과 별은 반 칸짜리 점으로 그리면 터미널에서 쪼개져 보여 공통 화면에서는 빼고 아래에서 한 칸씩 그림
        snow, stars = self.snow, self.stars
        self.snow, self.stars = [], []
        try:
            canvas = super().draw(view)
        finally:
            self.snow, self.stars = snow, stars
        self.draw_sky_dots(canvas)
        # 공통 화면이 그린 초승달을 지우고 글자 칸에 맞춘 둥근 달로 다시 표시
        mx = self.w - 9
        canvas.rect(mx - 4, 2, 9, 12, 17)
        for row, half in enumerate((2, 3, 3, 2)):
            canvas.rect(mx - half, 6 + row * 2, half * 2 + 1, 2, 230)
        self.draw_garland(canvas)
        if self.experiment.celebrating():
            self.draw_fireworks(canvas)
        return canvas

    # 눈과 별을 글자 한 칸에 맞춰 하늘이 비어 있는 자리에만 표시
    def draw_sky_dots(self, canvas):
        dots = [(x, y, 229) for x, y in self.stars if (x * 7 + y + int(self.t * 2)) % 9]
        dots += [(f[0], f[1], 255 if f[2] > 5 else 252) for f in self.snow]
        for x, y, color in dots:
            x, y = int(x), int(y) // 2 * 2
            if 0 <= x < self.w and 0 <= y < len(canvas.px) - 1 and canvas.px[y][x] in (17, 18) and canvas.px[y + 1][x] in (17, 18):
                canvas.rect(x, y, 1, 2, color)

    # 병정을 글자 칸에 맞는 짝수 줄에서 시작해 표시
    def draw_soldier(self, canvas, x, y):
        canvas.blit(SOLDIER_BIG, x, y // 2 * 2, ui.SOLDIER_PAL)

    # 맨 위 전구 줄을 글자 칸에 맞춰 끊기지 않는 줄과 큰 전구로 다시 표시
    def draw_garland(self, canvas):
        canvas.rect(0, 0, self.w, 4, 17)
        canvas.rect(0, 0, self.w, 2, 22)
        for x in range(4, self.w - 1, 8):
            canvas.rect(x, 2, 2, 2, ui.LIGHTS[(x // 8 + int(self.t * 2)) % len(ui.LIGHTS)])

    # PR 등록을 알리는 폭죽을 화면 전체에 고르게 표시
    def draw_fireworks(self, canvas):
        ex, ey = self.tree_cx - 6 - len(ELF_BIG[0]), self.guide_top + 12 - len(ELF_BIG) - 3
        for burst, (fx, fy) in enumerate(FIREWORK_SPOTS):
            # 폭죽마다 시작 시점을 어긋나게 해 번갈아 터지게 함
            phase = ((self.t + burst * 0.37) % 2.7) / 2.7
            cx, cy = int(self.w * fx), int(6 + (self.bottom - 10) * fy)
            # 엘프보다 높이 터지는 폭죽은 엘프 위에서, 낮게 터지는 폭죽은 바로 아래 바닥에서 올라감
            sx, sy = (ex, ey) if cy < ey else (cx, self.bottom)
            if phase < 0.3:
                for tail in range(5):
                    rise = max(0.0, phase / 0.3 - tail * 0.04)
                    canvas.set(int(sx + (cx - sx) * rise), int(sy + (cy - sy) * rise), 231 if tail == 0 else 226)
                continue
            spread = (phase - 0.3) / 0.7
            radius = 3 + spread * 30
            for ray in range(24):
                angle = ray * math.tau / 24
                color = 231 if spread < 0.12 else ui.LIGHTS[(burst + ray) % len(ui.LIGHTS)]
                # 끝나 가는 폭죽은 불꽃을 듬성듬성 남겨 사그라드는 모습으로 표시
                if spread > 0.7 and ray % 2:
                    continue
                for step in (1.0, 0.8, 0.6, 0.4):
                    canvas.set(int(cx + math.cos(angle) * radius * step), int(cy + math.sin(angle) * radius * step), color)

    # 안내소 옆의 큰 엘프를 수정 단계에 맞는 동작으로 표시
    def draw_elf(self, canvas, left, ground):
        phase = 'celebrating' if self.experiment.celebrating() else self.experiment.phase
        beat = int(self.t * 4) % 2
        dx = dy = 0
        sprite, palette = ELF_BIG, ELF_BIG_PAL
        if phase == 'celebrating':
            dy = -4 * beat
        elif phase in ('restarting', 'testing'):
            # 서버를 다시 켜고 시험하는 동안 안내소 왼쪽 빈 곳을 넓게 오감
            dx = -8 + int(math.sin(self.t * 2.5) * 6)
            sprite = ELF_BIG[:-2] + (ELF_STEP if beat else ELF_BIG[-2:])
        elif phase in ('analyzing', 'comparing'):
            dy = -2 * beat
        elif phase == 'failed':
            # 채택되지 않으면 색을 죽이고 주저앉은 모습으로 표시
            dy, palette = 2, {**ELF_BIG_PAL, 'G': 22, 'R': 88}
        # 두 줄씩 그린 모양이 글자 칸과 어긋나지 않도록 짝수 줄에서 시작
        top = ground - len(sprite) + dy
        top -= top % 2
        canvas.blit(sprite, left + dx, top, palette)
        if phase == 'modifying':
            # 코드를 고치는 동안 오른손의 망치를 올렸다 내림
            lift = 4 * beat
            canvas.rect(left + dx + 9, top + 12 - lift, 2, 2, 94)
            canvas.rect(left + dx + 11, top + 10 - lift, 3, 4, 250)
        if phase in ELF_SAYS:
            # 흰 바탕의 굵은 글씨와 꼬리로 엘프가 하는 말임을 알 수 있게 표시
            label = '  ' + ELF_SAYS[phase] + '  '
            row = max(0, top // 2 - 2)
            canvas.put(max(1, left + dx + 4 - ui.dw(label) // 2), row, label, 196 if phase == 'failed' else 16, 226 if phase == 'celebrating' else 231, True)
            canvas.put(left + dx + 4, row + 1, '▼', 226 if phase == 'celebrating' else 231)

    # 대칭 노점과 중앙 트리 및 직원 한 명이 있는 안내소 표시
    def draw_market(self, canvas, top):
        for x, name, stripes in self.booths:
            canvas.rect(x, top, 9, 1, 255)
            for column in range(9):
                canvas.rect(x + column, top + 1, 1, 3, stripes[(column // 2) % 2])
            canvas.rect(x, top + 4, 9, 4, 180)
            canvas.rect(x, top + 4, 9, 2, 94)
            canvas.put(x + (9 - ui.dw(name)) // 2, (top + 4) // 2, name, 230, 94, True)
            canvas.rect(x, top + 8, 9, 1, 130)
            canvas.set(x, top + 9, 94)
            canvas.set(x + 8, top + 9, 94)
        # 트리를 두 줄씩 같은 너비로 그려 글자 칸 안에서 모양이 어긋나지 않게 함
        base = self.gpx - self.gpx % 2
        tiers = max(2, min(9, (base - 10) // 2))
        for step in range(tiers):
            half = 2 + step - step // 3
            y = base - (tiers - step) * 2
            canvas.rect(self.tree_cx - half, y, half * 2 + 1, 2, 28)
            # 단마다 전구를 좌우로 번갈아 하나씩만 달아 깜빡이게 함
            if step:
                dx = (half - 1) * (1 if step % 2 else -1) * (step % 3 + 1) // 3
                canvas.rect(self.tree_cx + dx, y, 1, 2, ui.LIGHTS[(step + int(self.t * 2)) % len(ui.LIGHTS)])
        canvas.rect(self.tree_cx - 1, base, 3, 2, 94)
        canvas.rect(self.tree_cx, base - tiers * 2 - 2, 1, 2, 226)

        x, y = self.tree_cx - 6, self.guide_top
        # 지붕과 안쪽과 직원과 판매대를 모두 두 줄 단위로 그려 글자 칸 안에서 색이 갈리지 않게 함
        canvas.rect(x, y, 13, 2, 196)
        for column in range(0, 13, 4):
            canvas.rect(x + column, y, 2, 2, 255)
        canvas.rect(x, y + 2, 13, 10, 94)
        canvas.rect(x + 1, y + 2, 11, 8, 52)
        canvas.rect(self.tree_cx, y + 6, 1, 2, 223)
        canvas.rect(self.tree_cx - 1, y + 8, 3, 2, 33)
        canvas.rect(x, y + 10, 13, 2, 180)
        sign = '버그마스 마켓 안내소'
        canvas.put(self.tree_cx - ui.dw(sign) // 2, y // 2 - 1, sign, 226, 22, True)
        for person in self.queue:
            self.draw_visitor(canvas, *self.qpos(person.d), person.pal, person.walking)

    # 고객 한 명을 글자 칸에 맞는 짝수 줄에 표시
    def draw_visitor(self, canvas, x, y, palette, walking):
        canvas.blit(VISITOR_BIG_STEP if walking else VISITOR_BIG, x, int(y) // 2 * 2, palette)

    # 고객과 겹쳐도 엘프가 가려지지 않도록 고객을 모두 그린 뒤 맨 앞에 표시
    def draw_front(self, canvas):
        self.draw_elf(canvas, self.tree_cx - 10 - len(ELF_BIG[0]), self.guide_top + 12)

    # 채팅 명령을 트래픽 실험에 전달
    def command(self, line):
        parts = line.strip().split(None, 1)
        if not parts:
            return
        if parts[0] == 'experiment' and len(parts) > 1:
            self.experiment.command(parts[1])
        elif parts[0] == 'say' and len(parts) > 1:
            self.log(parts[1], 183, 'traffic')
        else:
            self.log('트래픽 명령: experiment normal / surge / stop / replay / compare', 223, 'traffic')

    # 기존 상태 형식에 실제 실험 정보 추가
    def snapshot_state(self):
        value = super().snapshot_state()
        value['experiment'] = self.experiment.status()
        value['traffic'].pop('elf', None)
        value['live']['traffic'] = 'experiment'
        return value


# 공통 화면의 픽셀 렌더러로 트래픽 화면 구성
def compose(world, width, height, paused=False):
    world.hits = []
    if width < 60 or height < 22:
        return [ui.seg_line([(f'60x22 이상 필요 (현재 {width}x{height})', 231)], width, 52)] + [' ' * width] * (height - 1)
    return world.experiment.render(world, width, height, paused, ui)


# 트래픽 화면의 키 입력 처리
def handle_key(world, key, state):
    key = key.lower()
    if key == 'q':
        state['quit'] = True
    elif key == ' ':
        state['paused'] = not state['paused']
    else:
        world.experiment.handle_key(key)


# 공통 마우스와 방향키 형식으로 입력 해석
def handle_input(world, buffer, state):
    i = 0
    while i < len(buffer):
        if buffer[i] != '\x1b':
            handle_key(world, buffer[i], state)
            i += 1
            continue
        mouse = ui.MOUSE.match(buffer, i)
        if mouse:
            button, x, y = (int(mouse.group(n)) for n in (1, 2, 3))
            if mouse.group(4) == 'M' and button == 0:
                for x0, x1, y0, y1, action in list(world.hits):
                    if x0 <= x <= x1 and y0 <= y <= y1:
                        action()
                        break
            i = mouse.end()
            continue
        escape = ui.CSI.match(buffer, i)
        if escape:
            sequence = escape.group(0)
            if len(sequence) == 3 and sequence[2] in ui.ARROWS:
                handle_key(world, ui.ARROWS[sequence[2]], state)
            i = escape.end()
            continue
        if buffer[i:i + 2] == '\x1bO' and i + 2 < len(buffer):
            handle_key(world, ui.ARROWS.get(buffer[i + 2], ''), state)
            i += 3
            continue
        if i == len(buffer) - 1:
            handle_key(world, '\x1b', state)
            i += 1
        elif ui.re.fullmatch(r'\x1b\[[0-9;<?]*', buffer[i:]):
            return buffer[i:]
        else:
            i += 1
    return ''


# 채팅 명령과 일시 정지 요청 처리
def read_commands(world, bridge, state):
    for line in bridge.read_commands():
        if line.strip().lower() in ('pause', 'resume'):
            state['paused'] = line.strip().lower() == 'pause'
        else:
            world.command(line)


# 바뀐 줄만 한 화면 갱신으로 묶어서 출력
def frame_update(frame, previous):
    changed = [f'\x1b[{row + 1};1H{line}' for row, line in enumerate(frame)
               if row >= len(previous) or line != previous[row]]
    return '\x1b[?2026h' + ''.join(changed) + '\x1b[?2026l' if changed else ''


# 네이티브 터미널에서 마켓 실행
def run_terminal(world, runtime):
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    bridge = ui.Bridge(str(runtime))
    state = {'quit': False, 'paused': False}
    pending = ''
    previous = time.monotonic()
    try:
        tty.setcbreak(fd)
        sys.stdout.write('\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1000h\x1b[?1006h')
        last_size = None
        previous_frame = []
        while not state['quit']:
            now = time.monotonic()
            dt, previous = min(.2, now - previous), now
            while select.select([fd], [], [], 0)[0]:
                pending = handle_input(world, pending + os.read(fd, 1024).decode('utf-8', 'ignore'), state)
            read_commands(world, bridge, state)
            if not state['paused']:
                world.update(dt)
            size = os.get_terminal_size()
            if size != last_size:
                sys.stdout.write('\x1b[2J')
                last_size = size
                previous_frame = []
            frame = compose(world, size.columns, size.lines, state['paused'])
            bridge.write_state(world, state['paused'])
            sys.stdout.write(frame_update(frame, previous_frame))
            previous_frame = frame
            sys.stdout.flush()
            time.sleep(max(0, 1 / ui.FPS - (time.monotonic() - now)))
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write('\x1b[?2026l\x1b[?7h\x1b[?1000l\x1b[?1006l\x1b[0m\x1b[?25h\x1b[?1049l')
        sys.stdout.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


# 기존 옆 패널 형식으로 트래픽 프레임 출력
def run_stream(world, runtime, width, height):
    bridge = ui.Bridge(str(runtime))
    state = {'quit': False, 'paused': False}
    try:
        old_lines = (runtime / 'pane_cmd').read_text().splitlines()
    except OSError:
        old_lines = []
    sequence = max([int(line.partition('\t')[0]) for line in old_lines if line.partition('\t')[0].isdigit()] or [-1])
    previous = time.monotonic()
    last = None
    while not state['quit']:
        now = time.monotonic()
        dt, previous = min(.2, now - previous), now
        try:
            lines = (runtime / 'pane_cmd').read_text().splitlines()
        except OSError:
            lines = []
        for line in lines:
            number, separator, command = line.partition('\t')
            if not separator or not number.isdigit() or int(number) <= sequence:
                continue
            sequence = int(number)
            op, _, arg = command.partition(' ')
            if op == 'key':
                handle_key(world, ui.PANE_KEYS.get(arg.lower(), arg), state)
            elif op == 'click':
                try:
                    x, y = (int(v) + 1 for v in arg.split())
                except ValueError:
                    continue
                for x0, x1, y0, y1, action in list(world.hits):
                    if x0 <= x <= x1 and y0 <= y <= y1:
                        action()
                        break
            elif op == 'size':
                try:
                    width, height = (max(20, int(v)) for v in arg.lower().split('x'))
                except ValueError:
                    continue
            else:
                world.command(command)
        read_commands(world, bridge, state)
        if not state['paused']:
            world.update(dt)
        frame = compose(world, width, height, state['paused'])
        bridge.write_state(world, state['paused'])
        value = json.dumps({'cols': width, 'blocks': ui.frame_blocks(frame), 'caught': [], 'hist': False, 'prs': []}, ensure_ascii=False)
        if value != last:
            try:
                print(value, flush=True)
            except (BrokenPipeError, OSError):
                return
            last = value
        time.sleep(max(0, 1 / 8 - (time.monotonic() - now)))


# 같은 서버에서 진행 중인 실험에만 다시 연결
def saved_run(runtime, server):
    try:
        value = json.loads((runtime / 'state.json').read_text()).get('experiment') or {}
        run = value.get('run') or {}
        if run.get('status') not in ('pending', 'running', 'stopping'):
            return None
        return value.get('run_id') if value.get('server') == server.rstrip('/') else None
    except (OSError, ValueError, AttributeError):
        return None


# 트래픽 폴더 안에서 프론트 실행
def main():
    parser = argparse.ArgumentParser(description='Merry Bug Mas 트래픽 전용 마켓')
    parser.add_argument('--server', default='http://127.0.0.1:8000')
    parser.add_argument('--run-id')
    parser.add_argument('--stream', action='store_true')
    parser.add_argument('--size', default='100x30')
    args = parser.parse_args()
    if not args.stream and not sys.stdin.isatty():
        parser.error('터미널에서 실행하세요. 옆 패널은 --stream을 사용하세요.')
    runtime = Path(os.environ.get('XMAS_MARKET_RUNTIME', ROOT / '.runtime'))
    session = Session(args.server, args.run_id or saved_run(runtime, args.server))
    world = TrafficWorld(session)
    session.start()
    try:
        if args.stream:
            width, height = (int(v) for v in args.size.lower().split('x'))
            run_stream(world, runtime, width, height)
        else:
            run_terminal(world, runtime)
    finally:
        session.close()
