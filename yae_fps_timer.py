"""
八重神子杀生樱·7.2.0 官方解包双时钟域帧率自适应预测 HUD (v7.2.1)

核心物理架构 (100% 对齐原神 7.2.0 正式解包 JSON + 8 段 120fps 实录素材标定):
  1. 7.2.0 配置层直读 (支持自动加载 genshin_7.2_yae 拆包 JSON，缺省内置精确 7.2.0 常量):
     - 创生物 GadgetID: 41058008 (Yae_ElementalArt_FoxTower)
     - 按键到生成前摇 (cast_to_spawn): 0.020s (按键->隐没) + 0.100s (隐没->CreateGadget) = 0.120s
     - 存续期 (UNIQUE_FoxTower_Life_Timer): 基础 14.500s / 7.x 强化 24.500s (真实时间) + KillSelf 0.250s
     - 启动延迟 (FoxTower_Damage_Handler_Delay): 0.800s (真实时间，0帧过渡挂载 Damage_Handler)
     - 攻击轮询 (FoxTower_Damage_Handler): thinkInterval = 3.000s (Update 渲染帧整毫秒累加 k=round(ft_ms)，
       溢出清零重算 acc_ms = 0，经 60.mp4/63.mp4 验证误差 <= 0.2ms)
     - 落雷蓄力 (FoxTower_Charge): thinkInterval = 0.850s (onThinkIntervalIsFixedUpdate = true，60Hz FixedUpdate
       精确 51 步，生成 ThunderFall 41058011..41058014 零额外延迟结算；KillSelf 0.25s 窗口内已启动蓄力可打完)
  2. RTSS 1024 帧微秒环形缓冲 + Present() 裂项相消去噪引擎 (RTSSFrameStream + RTSSPresentDenoiser):
     - 直接只读映射 RTSSSharedMemoryV2 的 dwStatFrameTimeBuf[1024] (偏移 924) 与写指针 (偏移 5020)；
     - 经实机观测，RTSS 记录的 Present()-to-Present() 帧时存在 Lag-1 ≈ -0.47 的相邻差分伪抖动 (eps[i]-eps[i-1])，
       若直接取 round(ft_ms) 会同时抹平快帧加速与慢帧减速。采用 W=8 帧裂项相消均值 (eps[i]-eps[i-W])/W，
       零曲线拟合即将 Present() 伪抖动压缩 8 倍，还原真实 CPU Time.deltaTime 供 Update 累加器使用。
  3. 共享元素附着 ICD 预测:
     - 3 株杀生樱共享 2500ms / 3-hit 附着序列 (计时器统御法则；7.x 3 株放 E 额外落雷 elementDurability=0.0 不占附着)。
  4. 纯正八重神子紫极简矢量 HUD:
     - 仅使用神子紫配色 (#140c24 / #1e1338 / #8b5cf6 / #a855f7 / #d8b4fe)，严禁任何杂色与闪烁。
     - 严格顺时针无跳变叶位轮转: 12点(最老/处刑位) -> 8点(次老) -> 4点(最新)。
"""

import sys
import os
import json
import time
import math
import struct
import threading
import collections
import ctypes
from ctypes import wintypes

from PyQt5.QtWidgets import QApplication, QWidget, QMenu, QInputDialog
from PyQt5.QtCore import Qt, QTimer, QPoint, QRectF, pyqtSignal, QObject
from PyQt5.QtGui import QPainter, QColor, QPen, QBrush, QFont, QPolygonF, QPainterPath

# ==================== Windows DPI Awareness & Win32 API ====================
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

FILE_MAP_READ = 0x0004
RTSS_SHARED_MEMORY_NAME = "RTSSSharedMemoryV2"
RTSS_SIGNATURE = 0x52545353  # "RTSS"
BASE_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
CHARGE_CONFIG_PATH = os.path.join(BASE_DIR, "yae_charge_coords.json")
SETTINGS_PATH = os.path.join(BASE_DIR, "yae_timer_settings.json")
SPEC_720_DIR = os.path.abspath(os.path.join(BASE_DIR, "..", "genshin_7.2_yae"))
SPEC_ODETTE_DIR = os.path.abspath(os.path.join(BASE_DIR, "..", "genshin_7.2_odette"))

kernel32.OpenFileMappingW.restype = wintypes.HANDLE
kernel32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.MapViewOfFile.restype = ctypes.c_void_p
kernel32.MapViewOfFile.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t
]
kernel32.UnmapViewOfFile.restype = wintypes.BOOL
kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.restype = wintypes.INT
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
]

SRCCOPY = 0x00CC0020


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL


# ==================== 7.2.0 正式解包常量加载层 ====================
class Yae720Config:
    """优先直读本地 genshin_7.2_yae 拆包 JSON，缺省使用完全一致的 7.2.0 精确常量"""
    def __init__(self, spec_dir: str = SPEC_720_DIR):
        self.base_life_time_s = 14.500
        self.perm3_life_bonus_s = 10.000
        self.kill_self_s = 0.250
        self.dh_delay_s = 0.800
        self.dh_think_interval_ms = 3000
        self.charge_think_s = 0.850
        self.fixed_dt_s = 1.0 / 60.0  # 60Hz FixedUpdate: 0.85s = 51 精确步
        self.key_to_vanish_s = 0.020
        self.vanish_to_spawn_s = 0.100
        self.elem_ball_cd_ms = 2500
        self.loaded_from_json = False
        self._try_load(spec_dir)

    @property
    def enhanced_life_time_s(self) -> float:
        return self.base_life_time_s + self.perm3_life_bonus_s

    @property
    def charge_fixed_steps(self) -> int:
        return max(1, int(round(self.charge_think_s / self.fixed_dt_s)))

    def _try_load(self, spec_dir: str):
        fox_path = os.path.join(spec_dir, "split_by_skill", "Avatar_Yae_ElementalArt_FoxTower_Material.json")
        if not os.path.exists(fox_path):
            return
        try:
            with open(fox_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            d = raw.get("Default", {})
            specials = d.get("abilitySpecials", {})
            mods = d.get("modifiers", {})

            if "FoxTower_LifeTime" in specials:
                self.base_life_time_s = float(specials["FoxTower_LifeTime"])

            delay_mod = mods.get("FoxTower_Damage_Handler_Delay", {})
            if "duration" in delay_mod:
                self.dh_delay_s = float(delay_mod["duration"])

            dh_mod = mods.get("FoxTower_Damage_Handler", {})
            if "thinkInterval" in dh_mod:
                self.dh_think_interval_ms = int(round(float(dh_mod["thinkInterval"]) * 1000.0))

            chg_mod = mods.get("FoxTower_Charge", {})
            if "thinkInterval" in chg_mod:
                self.charge_think_s = float(chg_mod["thinkInterval"])

            life_mod = mods.get("UNIQUE_FoxTower_Life_Timer", {})
            for act in life_mod.get("onRemoved", []):
                if act.get("$type") == "KillSelf" and "duration" in act:
                    self.kill_self_s = float(act["duration"])
                    break

            self.loaded_from_json = True
        except Exception:
            pass


YAE_CFG = Yae720Config()


class Odette720Config:
    """直读本地 genshin_7.2_odette 7.2.0 解包 JSON，缺省内置精确常量"""
    def __init__(self, spec_dir: str = SPEC_ODETTE_DIR):
        self.partner_duration_s = 20.0   # ProudGroup 15032 %11
        self.duration_extra_s = 1.0      # UNIQUE_Odette_Partner_MoveAsist_DurationController: PartnerDuration + 1.0
        self.die_delay_s = 0.1           # Partner_MoveAsist_Die: 0.1s FixedUpdate KillSelf
        self.attack_interval_s = 2.0     # AutoAttack_Handler: thinkInterval=2.0, onThinkIntervalIsFixedUpdate=true
        self.fixed_dt_s = 1.0 / 60.0     # 60Hz FixedUpdate: 2.0s = 120 精确步 (全帧率零漂移)
        self.e1_to_born_s = 0.300        # 120fps 实录标定: 按下 E1 -> 0.544 舞伴生成与 15s CD 启动
        self.attack_windup_s = 0.200     # 120fps 实录标定: AutoAttack 发令 -> 冰伤/附着落地
        self.e1_blue_comp_s = 0.038      # E1 按下 -> 蓝图标出现 0.023s + 2 帧确认 0.015s
        self.sucrose_swirl_cutoff_s = 1.05  # 120fps 实录(0.64s切砂糖+E命中) + 0.41s 人类看一眼+反应+切人余量
        self.loaded_from_json = False
        self._try_load(spec_dir)

    @property
    def total_life_s(self) -> float:
        return self.partner_duration_s + self.duration_extra_s + self.die_delay_s

    @property
    def attack_fixed_steps(self) -> int:
        return max(1, int(round(self.attack_interval_s / self.fixed_dt_s)))

    @property
    def windup_fixed_steps(self) -> int:
        return max(0, int(round(self.attack_windup_s / self.fixed_dt_s)))

    def _try_load(self, spec_dir: str):
        ma_path = os.path.join(spec_dir, "Avatar_Odette_ElementalArt_Partner_MoveAsist.json")
        if not os.path.exists(ma_path):
            return
        try:
            with open(ma_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            mods = raw.get("modifiers", {})
            aa = mods.get("AutoAttack_Handler", {})
            if "thinkInterval" in aa:
                self.attack_interval_s = float(aa["thinkInterval"])
            die = mods.get("Partner_MoveAsist_Die", {})
            if "thinkInterval" in die:
                self.die_delay_s = float(die["thinkInterval"])
            self.loaded_from_json = True
        except Exception:
            pass


ODETTE_CFG = Odette720Config()


# ==================== 《原神帧率学》单帧离散整毫秒物理工具 ====================
def frame_step_k_ms(ft_ms: float) -> int:
    """引擎 Update 计时器单帧整毫秒四舍五入步长: k = max(1, round(ft_ms))"""
    return max(1, int(ft_ms + 0.5))


def get_timer_ratio(fps: float) -> float:
    """名义单帧流速比 R = ft_ms / round(ft_ms) (无实时环形缓冲帧时作为回退估算)"""
    if fps <= 5.0:
        return 1.0
    ft_ms = 1000.0 / fps
    return ft_ms / float(frame_step_k_ms(ft_ms))


def compute_locked_frame_physics(set_fps: float, lock_kind: str = "external"):
    """
    依据固定锁帧数值与锁帧方式计算单帧真实物理耗时与引擎步长:
      - external (外部锁: RTSS / 显卡驱动, 无偏移): ft_ms = 1000.0 / set_fps
      - internal (内部锁: 游戏内设置 / 解锁器, -0.1ms 提前唤醒偏移):
        ft_ms = max(0.5001, (1000.0 / set_fps) - 0.100)
    返回 (eff_fps, ft_s, k_ms, ratio)
    """
    fps_val = max(10.0, min(2000.0, float(set_fps)))
    ft_ms = 1000.0 / fps_val
    if lock_kind == "internal":
        # 避免 >=1667 档导致 round(ft_ms)==0 进入冻结死区
        ft_ms = max(0.5001, ft_ms - 0.100)
    k_ms = frame_step_k_ms(ft_ms)
    eff_fps = 1000.0 / ft_ms
    ratio = ft_ms / float(k_ms)
    return eff_fps, ft_ms * 1e-3, k_ms, ratio


# ==================== RTSS Present() 裂项相消去噪器 ====================
class RTSSPresentDenoiser:
    """
    消除 RTSS Present()-to-Present() 差分噪声 (eps[i] - eps[i-1]) 的自适应裂项相消滤波器:
      - 通过在线 Lag-1 协方差实时辨识本机 DWM Present() 测量噪声标准差 sigma_eps:
        * 低噪声本机 (sigma_eps <= 0.14ms, 如实测 0.07~0.10ms): 用 W=2 保留真实跨 .500ms 断崖波动,
          彻底避免 116 / 176 / 277 FPS 被过度平滑锁死在上限整数毫秒；
        * 高噪声环境 (sigma_eps > 0.14ms, 如 0.25ms): 按帧时分档用 W=5 (<=200 FPS) 或 W=8 (>200 FPS)。
    """
    def __init__(self, window: int = 8, low_fps_window: int = 5, low_noise_window: int = 2):
        self.window = max(1, int(window))
        self.low_fps_window = max(1, min(self.window, int(low_fps_window)))
        self.low_noise_window = max(1, min(self.window, int(low_noise_window)))
        self.buf = collections.deque(maxlen=self.window)
        self.buf_sum_ms = 0.0
        self.prev_ft_ms = None
        self.ema_mean_ms = None
        self.ema_cov1 = 0.0
        self.noise_samples = 0

    def reset(self):
        self.buf.clear()
        self.buf_sum_ms = 0.0
        self.prev_ft_ms = None
        self.ema_mean_ms = None
        self.ema_cov1 = 0.0
        self.noise_samples = 0

    def get_estimated_sigma_eps(self) -> float:
        return math.sqrt(max(0.0, -self.ema_cov1))

    def push_ms(self, ft_ms: float) -> int:
        if self.ema_mean_ms is None:
            self.ema_mean_ms = ft_ms
        else:
            # 过滤切屏/加载等异常大卡顿尖峰，仅用正常稳态帧更新 sigma_eps
            if self.prev_ft_ms is not None and abs(ft_ms - self.prev_ft_ms) <= 2.5:
                d0 = self.prev_ft_ms - self.ema_mean_ms
                d1 = ft_ms - self.ema_mean_ms
                self.ema_cov1 = 0.96 * self.ema_cov1 + 0.04 * (d0 * d1)
                self.noise_samples += 1
            self.ema_mean_ms = 0.96 * self.ema_mean_ms + 0.04 * ft_ms
        self.prev_ft_ms = ft_ms

        if len(self.buf) == self.window:
            self.buf_sum_ms -= self.buf[0]
        self.buf.append(ft_ms)
        self.buf_sum_ms += ft_ms

        n = len(self.buf)
        mean_full = self.buf_sum_ms / float(n)
        sigma_eps = self.get_estimated_sigma_eps()

        if self.noise_samples >= 16 and sigma_eps <= 0.140:
            w_use = min(n, self.low_noise_window)
        elif mean_full >= 5.0:
            w_use = min(n, self.low_fps_window)
        else:
            w_use = n

        if w_use < n:
            tail_sum = 0.0
            for i in range(1, w_use + 1):
                tail_sum += self.buf[-i]
            return frame_step_k_ms(tail_sum / float(w_use))
        return frame_step_k_ms(mean_full)


# ==================== RTSS 1024帧微秒环形缓冲读取器 ====================
class RTSSFrameStream:
    """
    只读消费 RTSSSharedMemoryV2 中 YuanShen.exe / GenshinImpact.exe 的真实逐帧耗时:
      - 偏移 264..284: dwFlags, dwTime0, dwTime1, dwFrames, dwFrameTime
      - 偏移 924..5019: dwStatFrameTimeBuf[1024] (每渲染帧精确微秒耗时 uint32)
      - 偏移 5020:      dwStatFrameTimeBufPos (环形写指针 0..1023)
    使用 RTSSPresentDenoiser(window=8) 对 Present() 差分抖动做裂项相消后输出 (ft_us, k_ms)，
    并同步统计去噪后的近期有效流速比 effective_ratio = sum(ft_ms) / sum(k_ms)。
    """
    TARGET_NAMES = ("yuanshen.exe", "genshinimpact.exe")

    def __init__(self, default_fps: float = 120.0, denoise_window: int = 8):
        self.h_map = None
        self.p_view = None
        self.cached_slot = None
        self.cached_pid = 0
        self.last_ring_pos = None
        self.display_fps = default_fps
        self.denoiser = RTSSPresentDenoiser(window=denoise_window)
        self.recent_frames = collections.deque(maxlen=240)  # (ft_ms, denoised_k_ms)
        self._sum_ms = 0.0
        self._sum_k = 0
        self._resync_cnt = 0

    def _open_mapping(self) -> bool:
        if self.p_view:
            return True
        h = kernel32.OpenFileMappingW(FILE_MAP_READ, False, RTSS_SHARED_MEMORY_NAME)
        if not h:
            return False
        p = kernel32.MapViewOfFile(h, FILE_MAP_READ, 0, 0, 0)
        if not p:
            kernel32.CloseHandle(h)
            return False
        self.h_map = h
        self.p_view = p
        return True

    def close(self):
        if self.p_view:
            kernel32.UnmapViewOfFile(self.p_view)
            self.p_view = None
        if self.h_map:
            kernel32.CloseHandle(self.h_map)
            self.h_map = None
        self.cached_slot = None
        self.cached_pid = 0
        self.last_ring_pos = None
        self.denoiser.reset()
        self.recent_frames.clear()
        self._sum_ms = 0.0
        self._sum_k = 0
        self._resync_cnt = 0

    def get_effective_ratio(self) -> float:
        """返回近期去噪后的实测逐帧有效流速比 sum(ft_ms) / sum(k_ms)，用于预测倒计时"""
        if len(self.recent_frames) >= 16 and self._sum_k > 0:
            return self._sum_ms / float(self._sum_k)
        return get_timer_ratio(self.display_fps)

    def _find_game_entry(self, entry_sz: int, arr_off: int, arr_sz: int):
        if self.cached_slot is not None and 0 <= self.cached_slot < arr_sz:
            ep = self.p_view + arr_off + self.cached_slot * entry_sz
            head = ctypes.string_at(ep, 264)
            pid = struct.unpack_from("<I", head, 0)[0]
            if pid != 0 and pid == self.cached_pid:
                name = head[4:264].split(b"\x00", 1)[0].decode("utf-8", errors="ignore").lower()
                if any(t in name for t in self.TARGET_NAMES):
                    return ep, pid

        best_ep = None
        best_pid = 0
        best_t1 = -1
        for i in range(arr_sz):
            ep = self.p_view + arr_off + i * entry_sz
            head = ctypes.string_at(ep, 284)
            pid = struct.unpack_from("<I", head, 0)[0]
            if pid == 0:
                continue
            name = head[4:264].split(b"\x00", 1)[0].decode("utf-8", errors="ignore").lower()
            if any(t in name for t in self.TARGET_NAMES):
                _, _, t1, _, _ = struct.unpack_from("<IIIII", head, 264)
                if int(t1) >= best_t1:
                    best_t1 = int(t1)
                    best_ep = ep
                    best_pid = pid
                    self.cached_slot = i

        if best_ep is not None:
            if best_pid != self.cached_pid:
                self.cached_pid = best_pid
                self.last_ring_pos = None
                self.denoiser.reset()
                self.recent_frames.clear()
                self._sum_ms = 0.0
                self._sum_k = 0
                self._resync_cnt = 0
            return best_ep, best_pid

        self.cached_slot = None
        self.cached_pid = 0
        self.last_ring_pos = None
        return None, 0

    def _consume_ring_frame(self, ft_us: int):
        ft_ms = ft_us * 1e-3
        k_ms = self.denoiser.push_ms(ft_ms)
        if len(self.recent_frames) == 240:
            old_ms, old_k = self.recent_frames[0]
            self._sum_ms -= old_ms
            self._sum_k -= old_k
        self.recent_frames.append((ft_ms, k_ms))
        self._sum_ms += ft_ms
        self._sum_k += k_ms
        self._resync_cnt += 1
        if self._resync_cnt >= 2400:
            self._resync_cnt = 0
            self._sum_ms = sum(fm for fm, _ in self.recent_frames)
            self._sum_k = sum(km for _, km in self.recent_frames)
        return k_ms

    def poll_new_frames(self):
        """返回 ([(ft_us, k_ms), ...], game_found_bool, display_fps_float)"""
        if not self._open_mapping():
            return [], False, self.display_fps

        try:
            hdr = ctypes.string_at(self.p_view, 20)
            sig, ver, entry_sz, arr_off, arr_sz = struct.unpack_from("<IIIII", hdr, 0)
            if sig != RTSS_SIGNATURE or arr_sz == 0 or entry_sz < 284:
                self.close()
                return [], False, self.display_fps

            ep, pid = self._find_game_entry(entry_sz, arr_off, arr_sz)
            if ep is None or pid == 0:
                return [], False, self.display_fps

            base_buf = ctypes.string_at(ep + 264, 20)
            _, dw_t0, dw_t1, dw_frames, dw_ft = struct.unpack_from("<IIIII", base_buf, 0)

            osd_fps = 0.0
            if dw_t1 > dw_t0 and dw_frames > 0:
                osd_fps = 1000.0 * float(dw_frames) / float(dw_t1 - dw_t0)

            new_frames = []
            has_ring = (ver >= 0x00020005 and entry_sz >= 5028)
            if has_ring:
                if self.last_ring_pos is None:
                    ring_blob = ctypes.string_at(ep + 924, 4100)
                    pos = struct.unpack_from("<I", ring_blob, 4096)[0]
                    if 0 <= pos < 1024:
                        ring = struct.unpack_from("<1024I", ring_blob, 0)
                        # 首次挂载时用环形缓冲最近 64 帧预热去噪器与流速比，避免首 E 冷启动偏差
                        idx = (pos - 64) % 1024
                        for _ in range(64):
                            ft_us = ring[idx]
                            if 500 <= ft_us <= 250000:
                                self._consume_ring_frame(ft_us)
                            idx = (idx + 1) % 1024
                        self.last_ring_pos = pos
                else:
                    pos = struct.unpack_from("<I", ctypes.string_at(ep + 5020, 4), 0)[0]
                    if 0 <= pos < 1024 and pos != self.last_ring_pos:
                        last_p = self.last_ring_pos
                        if pos > last_p:
                            cnt = pos - last_p
                            seg = ctypes.string_at(ep + 924 + last_p * 4, cnt * 4)
                            ft_list = struct.unpack_from(f"<{cnt}I", seg, 0)
                        else:
                            cnt1 = 1024 - last_p
                            seg1 = ctypes.string_at(ep + 924 + last_p * 4, cnt1 * 4)
                            ft_list = struct.unpack_from(f"<{cnt1}I", seg1, 0)
                            if pos > 0:
                                seg2 = ctypes.string_at(ep + 924, pos * 4)
                                ft_list = ft_list + struct.unpack_from(f"<{pos}I", seg2, 0)
                        for ft_us in ft_list:
                            if 500 <= ft_us <= 250000:
                                k_ms = self._consume_ring_frame(ft_us)
                                new_frames.append((ft_us, k_ms))
                        self.last_ring_pos = pos

            if 5.0 <= osd_fps <= 999.0:
                self.display_fps = osd_fps
            elif self.recent_frames:
                avg_ms = self._sum_ms / float(len(self.recent_frames))
                if avg_ms > 0:
                    self.display_fps = max(5.0, min(999.0, 1000.0 / avg_ms))
            elif 1000 <= dw_ft <= 200000:
                self.display_fps = max(5.0, min(999.0, 1000000.0 / float(dw_ft)))

            return new_frames, True, self.display_fps
        except Exception:
            self.close()
            return [], False, self.display_fps


# ==================== 单株杀生樱 7.2.0 双时钟域状态机 ====================
class SesshouSakura:
    """
    100% 复现 7.2.0 Avatar_Yae_ElementalArt_FoxTower_Material.json 状态机:
      1. Cast -> CreateGadget (41058008): 0.120s (按键) / 0.100s (隐没)
      2. UNIQUE_FoxTower_Life_Timer: 14.500s / 24.500s (真实时间) + KillSelf 0.250s -> 14.750s / 24.750s 销毁
      3. FoxTower_Damage_Handler_Delay: 0.800s (真实时间) -> onRemoved 0帧挂载 FoxTower_Damage_Handler
      4. FoxTower_Damage_Handler:
         - onAdded 立即施加首轮 FoxTower_Charge
         - onThinkInterval = 3000ms (Update: 每渲染帧 acc_ms += round(ft_ms)，达标清零 acc_ms = 0 施加 Charge)
      5. FoxTower_Charge:
         - thinkInterval = 0.850s, onThinkIntervalIsFixedUpdate = true (60Hz FixedUpdate 精确 51 步)
         - 到达后零延迟创建 ThunderFall_Level1..4 (41058011..41058014) 结算十字星落雷
    """
    def __init__(self, slot_id: int, cfg: Yae720Config = YAE_CFG):
        self.slot_id = slot_id
        self.cfg = cfg
        self.active = False

        self.life_time_s = cfg.enhanced_life_time_s
        self.entity_end_s = self.life_time_s + cfg.kill_self_s
        self.spawn_delay_s = cfg.key_to_vanish_s + cfg.vanish_to_spawn_s

        self.elapsed_since_key_s = 0.0
        self.spawned = False
        self.gadget_alive = False
        self.gadget_age_s = 0.0

        self.dh_mounted = False
        self.delay_elapsed_s = 0.0
        self.think_acc_ms = 0

        self.fixed_accum_s = 0.0
        self.charges = []  # 每个元素为当前飞行/蓄力中 FoxTower_Charge 剩余 FixedUpdate 步数
        self.hit_count = 0
        self.display_progress = 0.0

    def activate(self, enhanced_7x: bool = True, initial_elapsed_s: float = 0.0, from_vanish: bool = False):
        self.active = True
        self.life_time_s = self.cfg.enhanced_life_time_s if enhanced_7x else self.cfg.base_life_time_s
        self.entity_end_s = self.life_time_s + self.cfg.kill_self_s
        self.spawn_delay_s = (
            self.cfg.vanish_to_spawn_s
            if from_vanish
            else (self.cfg.key_to_vanish_s + self.cfg.vanish_to_spawn_s)
        )

        self.elapsed_since_key_s = 0.0
        self.spawned = False
        self.gadget_alive = False
        self.gadget_age_s = 0.0
        self.dh_mounted = False
        self.delay_elapsed_s = 0.0
        self.think_acc_ms = 0
        self.fixed_accum_s = 0.0
        self.charges = []
        self.hit_count = 0
        self.display_progress = 0.0

        if initial_elapsed_s > 0.0005:
            step_s = 1.0 / 120.0
            rem = min(0.500, initial_elapsed_s)
            while rem > 1e-6:
                dt = min(step_s, rem)
                self.step_frame(dt, frame_step_k_ms(dt * 1000.0))
                rem -= dt

    def deactivate(self):
        self.active = False
        self.spawned = False
        self.gadget_alive = False
        self.dh_mounted = False
        self.charges = []
        self.hit_count = 0
        self.display_progress = 0.0

    def _start_charge(self):
        self.charges.append(self.cfg.charge_fixed_steps)

    def step_frame(self, ft_s: float, k_ms: int):
        """按单渲染帧同时推进 Update (整毫秒)、Duration (真实时间) 与 60Hz FixedUpdate"""
        if not self.active:
            return []

        events = []
        self.elapsed_since_key_s += ft_s

        # 1. 推进 60Hz FixedUpdate 时钟 (驱动 FoxTower_Charge 0.85s 蓄力)
        self.fixed_accum_s += ft_s
        fixed_dt = self.cfg.fixed_dt_s
        fixed_steps_now = 0
        while self.fixed_accum_s + 1e-12 >= fixed_dt:
            self.fixed_accum_s -= fixed_dt
            fixed_steps_now += 1

        if fixed_steps_now > 0 and self.charges:
            still_charging = []
            for rem_steps in self.charges:
                nxt = rem_steps - fixed_steps_now
                if nxt <= 0:
                    self.hit_count += 1
                    self.display_progress = 0.0
                    events.append("HIT")
                else:
                    still_charging.append(nxt)
            self.charges = still_charging

        # 2. 推进创生物生命周期与 Update Modifier 链
        if not self.spawned:
            if self.elapsed_since_key_s + 1e-9 >= self.spawn_delay_s:
                self.spawned = True
                self.gadget_alive = True
                self.gadget_age_s = 0.0
                self.delay_elapsed_s = 0.0
                self.dh_mounted = False
                self.think_acc_ms = 0
        elif self.gadget_alive:
            self.gadget_age_s += ft_s
            if self.gadget_age_s + 1e-9 >= self.entity_end_s:
                self.gadget_alive = False
            else:
                if not self.dh_mounted:
                    self.delay_elapsed_s += ft_s
                    if self.delay_elapsed_s + 1e-9 >= self.cfg.dh_delay_s:
                        # Delay 到期 0 帧挂载 Damage_Handler 并立刻 onAdded 触发首次 Charge
                        self.dh_mounted = True
                        self.think_acc_ms = 0
                        self._start_charge()
                else:
                    self.think_acc_ms += k_ms
                    if self.think_acc_ms >= self.cfg.dh_think_interval_ms:
                        # 经 60/63 FPS 实测证伪余数结转，确认引擎执行清零重算 (zero_reset)
                        self.think_acc_ms = 0
                        self._start_charge()

        # 3. 本体已走完 Life_Timer + KillSelf(0.25s) 且无未落地蓄力雷球 -> 退场
        if self.spawned and (not self.gadget_alive) and (not self.charges):
            self.deactivate()
            events.append("EXPIRED")

        return events

    def will_fire_again(self, eff_ratio: float) -> bool:
        if not self.active:
            return False
        if self.charges or (not self.spawned) or (not self.dh_mounted):
            return True
        if not self.gadget_alive:
            return False
        rem_dh_s = max(0.0, (self.cfg.dh_think_interval_ms - self.think_acc_ms) / 1000.0) * eff_ratio
        return (self.gadget_age_s + rem_dh_s) < (self.entity_end_s + 0.015)

    def get_remaining_real_time(self, eff_ratio: float) -> float:
        """返回距离下一发十字星落雷 (或消散退场) 的精确真实秒数"""
        if not self.active:
            return 999.0
        if self.charges:
            return max(0.0, self.charges[0] * self.cfg.fixed_dt_s - self.fixed_accum_s)
        if not self.spawned:
            return max(
                0.0,
                (self.spawn_delay_s + self.cfg.dh_delay_s + self.cfg.charge_think_s) - self.elapsed_since_key_s,
            )
        if not self.dh_mounted:
            return max(0.0, self.cfg.dh_delay_s - self.delay_elapsed_s) + self.cfg.charge_think_s
        if not self.gadget_alive:
            return 0.0

        rem_dh_s = max(0.0, (self.cfg.dh_think_interval_ms - self.think_acc_ms) / 1000.0) * eff_ratio
        if (self.gadget_age_s + rem_dh_s) >= (self.entity_end_s + 0.015):
            return max(0.0, self.entity_end_s - self.gadget_age_s)

        return rem_dh_s + self.cfg.charge_think_s

    def get_progress(self, eff_ratio: float) -> float:
        """严格单调递增的平滑进度 [0.0, 1.0]，绝不回退或闪烁"""
        if not self.active:
            return 0.0
        if not self.will_fire_again(eff_ratio):
            return self.display_progress

        rem_s = self.get_remaining_real_time(eff_ratio)
        if self.hit_count == 0:
            total_s = self.spawn_delay_s + self.cfg.dh_delay_s + self.cfg.charge_think_s
        else:
            total_s = (self.cfg.dh_think_interval_ms / 1000.0) * eff_ratio

        raw = 1.0 - (rem_s / max(0.1, total_s))
        clamped = max(0.0, min(1.0, raw))
        if clamped > self.display_progress:
            self.display_progress = clamped
        return self.display_progress


# ==================== 3 株杀生樱协同队列与元素附着 ICD 引擎 ====================
class YaeCombatEngine:
    """管理 3 株杀生樱顺时针队列与共享 2.500s(真实时间) / 3-hit 元素附着 ICD"""
    ICD_WINDOW_S = 2.500

    def __init__(self, cfg: Yae720Config = YAE_CFG):
        self.cfg = cfg
        self.totems = [SesshouSakura(0, cfg), SesshouSakura(1, cfg), SesshouSakura(2, cfg)]
        self.active_queue = collections.deque()  # [最老, 次老, 最新]
        self.display_slots = [None, None, None]  # [12点, 4点, 8点] 视觉槽位 (连按 E 时冻结防乱跳)
        self.time_since_plant_s = 999.0
        self.order_settle_delay_s = 0.85
        self.enhanced_7x_enabled = True  # 默认 7.x 强化 (24.5s 寿命，Q 不删柱)

        # 共享元素附着 ICD 状态 (严格按真实时间 2.500s + 3-hit 计数器运行，不吃高帧加速)
        self.icd_active = False
        self.icd_elapsed_s = 0.0
        self.icd_hit_count = 0

    def _sync_display_to_queue(self):
        """按 [12点(最老), 4点(最新), 8点(次老)] 同步真实新旧队列"""
        res = [None, None, None]
        q = self.active_queue
        if len(q) >= 3:
            res[0], res[2], res[1] = q[0], q[1], q[2]
        elif len(q) == 2:
            res[0], res[2] = q[0], q[1]
        elif len(q) == 1:
            res[0] = q[0]
        self.display_slots = res

    def plant_totem(self, initial_elapsed_s: float = 0.0, from_vanish: bool = False):
        active_slots = [i for i, t in enumerate(self.totems) if t.active]
        if len(active_slots) < 3:
            target_idx = next(i for i in range(3) if not self.totems[i].active)
        else:
            target_idx = self.active_queue.popleft() if self.active_queue else 0

        if target_idx in self.active_queue:
            self.active_queue.remove(target_idx)

        self.totems[target_idx].activate(
            enhanced_7x=self.enhanced_7x_enabled,
            initial_elapsed_s=initial_elapsed_s,
            from_vanish=from_vanish,
        )
        self.active_queue.append(target_idx)
        self.time_since_plant_s = 0.0

        # 连按 E 冻结视觉位置: 已被占据的槽位原地重置，新槽位按 12点->8点->4点 补空，绝不在连按中乱跳!
        if target_idx not in self.display_slots:
            for p_order in (0, 2, 1):
                if self.display_slots[p_order] is None:
                    self.display_slots[p_order] = target_idx
                    break

    def clear_all(self):
        for t in self.totems:
            t.deactivate()
        self.active_queue.clear()
        self.display_slots = [None, None, None]
        self.time_since_plant_s = 999.0
        self.icd_active = False
        self.icd_elapsed_s = 0.0
        self.icd_hit_count = 0

    def step_frame(self, ft_s: float, k_ms: int):
        self.time_since_plant_s += ft_s

        if self.icd_active:
            self.icd_elapsed_s += ft_s
            if self.icd_elapsed_s + 1e-9 >= self.ICD_WINDOW_S:
                self.icd_active = False
                self.icd_elapsed_s = 0.0
                self.icd_hit_count = 0

        expired_any = False
        for idx in list(self.active_queue):
            t = self.totems[idx]
            events = t.step_frame(ft_s, k_ms)
            for ev in events:
                if ev == "HIT":
                    if not self.icd_active:
                        self.icd_active = True
                        self.icd_elapsed_s = 0.0
                        self.icd_hit_count = 1
                    else:
                        self.icd_hit_count += 1
                elif ev == "EXPIRED":
                    if idx in self.active_queue:
                        self.active_queue.remove(idx)
                    for pos in range(3):
                        if self.display_slots[pos] == idx:
                            self.display_slots[pos] = None
                    expired_any = True

        # 停止按 E 超过 0.85s 后 (或有柱子自然到期) 再统一切回 [12点最老 -> 8点次老 -> 4点最新]
        if expired_any or (self.time_since_plant_s >= self.order_settle_delay_s):
            self._sync_display_to_queue()

    def predict_next_hits_icd(self, eff_ratio: float):
        """预测在场各株杀生樱下一发落雷是否触发雷元素附着 (True = 淡紫亮标, False = 常态暗紫标)"""
        upcoming = []
        for rank, idx in enumerate(self.active_queue):
            t = self.totems[idx]
            if t.active and t.will_fire_again(eff_ratio):
                upcoming.append((t.get_remaining_real_time(eff_ratio), rank, idx))

        if not upcoming:
            return {}

        upcoming.sort(key=lambda item: (item[0], item[1]))
        sim_active = self.icd_active
        sim_elapsed_s = float(self.icd_elapsed_s)
        sim_hit_count = self.icd_hit_count
        prev_rem_s = 0.0
        result = {}

        for rem_s, _, idx in upcoming:
            dt_real = max(0.0, rem_s - prev_rem_s)
            prev_rem_s = rem_s

            if sim_active:
                sim_elapsed_s += dt_real
                if sim_elapsed_s + 1e-6 >= self.ICD_WINDOW_S:
                    sim_active = False
                    sim_elapsed_s = 0.0
                    sim_hit_count = 0

            if not sim_active:
                result[idx] = True
                sim_active = True
                sim_elapsed_s = 0.0
                sim_hit_count = 1
            else:
                sim_hit_count += 1
                result[idx] = ((sim_hit_count - 1) % 3 == 0)

        return result


# ==================== 奥黛塔舞伴 7.2.0 60Hz FixedUpdate 挂冰状态机 ====================
class OdettePartnerEngine:
    """
    严格复现 7.2.0 Avatar_Odette_ElementalArt_Partner_MoveAsist.json:
      - 按下 E1 -> +0.300s 生成主控体 41150002 (与 15s CD 同步启动)
      - AutoAttack_Handler: thinkInterval = 2.000s, onThinkIntervalIsFixedUpdate = true
        (60Hz FixedUpdate 精确 120 步，60/116/119/387 FPS 下全帧率零漂移!)
      - 每次协同发令后约 +0.200s 冰伤落地 (attenuationTag="" 独立弱冰，立刻消雷底)
      - 存续期 21.0s + 0.1s Die = 21.1s (共 10 刀)；开大 Q 可把存续期续满回 21.0s
    """
    def __init__(self, cfg: Odette720Config = ODETTE_CFG):
        self.cfg = cfg
        self.active = False
        self.elapsed_since_e1_s = 0.0
        self.born = False
        self.partner_age_s = 0.0
        self.fixed_accum_s = 0.0
        self.steps_until_trigger = 0
        self.pending_windups = []  # 正在挥刀落地中的剩余 FixedUpdate 步数
        self.hit_count = 0

    def activate(self, initial_elapsed_s: float = 0.0):
        self.active = True
        self.elapsed_since_e1_s = 0.0
        self.born = False
        self.partner_age_s = 0.0
        self.fixed_accum_s = 0.0
        self.steps_until_trigger = self.cfg.attack_fixed_steps
        self.pending_windups = []
        self.hit_count = 0

        if initial_elapsed_s > 0.0005:
            step_s = 1.0 / 120.0
            rem = min(0.500, initial_elapsed_s)
            while rem > 1e-6:
                dt = min(step_s, rem)
                self.step_frame(dt)
                rem -= dt

    def deactivate(self):
        self.active = False
        self.born = False
        self.pending_windups = []
        self.hit_count = 0

    def renew_by_burst(self):
        """奥黛塔开大 Q (Avatar_Odette_Burst_CreatePartner): 续满舞伴存续期回 21.0s"""
        if self.active and self.born:
            self.partner_age_s = 0.0

    def step_frame(self, ft_s: float):
        if not self.active:
            return []
        events = []
        self.elapsed_since_e1_s += ft_s

        if not self.born:
            if self.elapsed_since_e1_s + 1e-9 >= self.cfg.e1_to_born_s:
                self.born = True
                self.partner_age_s = 0.0
                self.fixed_accum_s = 0.0
                self.steps_until_trigger = self.cfg.attack_fixed_steps
            return events

        self.partner_age_s += ft_s
        alive = (self.partner_age_s + 1e-9 < self.cfg.total_life_s)

        # 严格 60Hz FixedUpdate 步进
        self.fixed_accum_s += ft_s
        fixed_dt = self.cfg.fixed_dt_s
        steps_now = 0
        while self.fixed_accum_s + 1e-12 >= fixed_dt:
            self.fixed_accum_s -= fixed_dt
            steps_now += 1

        if steps_now > 0:
            # 1. 推进已挥出但尚未落地的冰伤前摇
            if self.pending_windups:
                still = []
                for rem_w in self.pending_windups:
                    nxt = rem_w - steps_now
                    if nxt <= 0:
                        self.hit_count += 1
                        events.append("CRYO_HIT")
                    else:
                        still.append(nxt)
                self.pending_windups = still

            # 2. 推进 2.000s (120步) AutoAttack_Handler 节拍
            if alive:
                self.steps_until_trigger -= steps_now
                while self.steps_until_trigger <= 0:
                    self.steps_until_trigger += self.cfg.attack_fixed_steps
                    if self.cfg.windup_fixed_steps > 0:
                        self.pending_windups.append(self.cfg.windup_fixed_steps)
                    else:
                        self.hit_count += 1
                        events.append("CRYO_HIT")

        if (not alive) and (not self.pending_windups):
            self.deactivate()
            events.append("EXPIRED")

        return events

    def get_remaining_cryo_s(self) -> float:
        """返回距离奥黛塔下一次独立弱冰落地(消雷底)的精确剩余秒数"""
        if not self.active:
            return 999.0
        if self.pending_windups:
            return max(0.0, self.pending_windups[0] * self.cfg.fixed_dt_s - self.fixed_accum_s)
        if not self.born:
            rem_born = max(0.0, self.cfg.e1_to_born_s - self.elapsed_since_e1_s)
            return rem_born + self.cfg.attack_interval_s + self.cfg.attack_windup_s
        # 若下一次发令会晚于存续结束，则不再会有新冰
        rem_trig = max(0.0, self.steps_until_trigger * self.cfg.fixed_dt_s - self.fixed_accum_s)
        if (self.partner_age_s + rem_trig) >= self.cfg.total_life_s:
            return max(0.0, self.cfg.total_life_s - self.partner_age_s)
        return rem_trig + self.cfg.attack_windup_s

    def will_attack_again(self) -> bool:
        if not self.active:
            return False
        if self.pending_windups or (not self.born):
            return True
        rem_trig = max(0.0, self.steps_until_trigger * self.cfg.fixed_dt_s - self.fixed_accum_s)
        return (self.partner_age_s + rem_trig) < self.cfg.total_life_s

    def get_remaining_ratio(self) -> float:
        """返回 [0.0, 1.0] 剩余安全扩雷比例 (1.0=刚打完冰最安全三扇全满 -> 0.0=即将劈冰扫空)"""
        if not self.active or (not self.will_attack_again()):
            return 0.0
        rem_s = self.get_remaining_cryo_s()
        return max(0.0, min(1.0, rem_s / max(0.1, self.cfg.attack_interval_s)))

    def get_life_remaining_s(self) -> float:
        if not self.active:
            return 0.0
        if not self.born:
            return self.cfg.total_life_s
        return max(0.0, self.cfg.total_life_s - self.partner_age_s)


class VVShredTimer:
    """
    翠绿之影 4 件套 (风套 10.0s 减抗) 过程与预提醒计时器:
      - 切至风系角色(如砂糖)按 E/Q 后约 +0.50s 扩散命中 (20.25.33.07.mp4 实测) 开启 10.0s 减抗；
      - 核辐射三扇顺时针扫空展示 10.0s 全过程，最后 2.0s 进入预提醒窗口 (提前给你反应时间补风套)。
    """
    DURATION_S = 10.0
    PRE_WARN_S = 2.0
    CAST_WINDUP_S = 0.50

    def __init__(self):
        self.active = False
        self.windup_rem_s = 0.0
        self.rem_s = 0.0

    def trigger(self, windup_s: float = CAST_WINDUP_S):
        self.active = True
        self.windup_rem_s = max(0.0, windup_s)
        self.rem_s = self.DURATION_S

    def reset(self):
        self.active = False
        self.windup_rem_s = 0.0
        self.rem_s = 0.0

    def step_frame(self, ft_s: float):
        if not self.active:
            return
        if self.windup_rem_s > 0.0:
            self.windup_rem_s -= ft_s
            if self.windup_rem_s >= 0.0:
                return
            ft_s = -self.windup_rem_s
            self.windup_rem_s = 0.0
        self.rem_s = max(0.0, self.rem_s - ft_s)
        if self.rem_s <= 0.0:
            self.active = False

    def get_ratio(self) -> float:
        return max(0.0, min(1.0, self.rem_s / self.DURATION_S)) if self.active else 0.0

    def is_pre_warn(self) -> bool:
        """剩余 <= 2.0s 或已断风套时返回 True，提前预提醒补风套"""
        return (not self.active) or (self.rem_s <= self.PRE_WARN_S)


class YaeChargeTracker:
    """
    八重神子 3 层 E 充能队列与『本轮蓄能能否稳放 3E』推演器:
      - 官方 7.2.0 技能表 (10582): cdTime = 4.000s / 层, maxChargeNum = 3；
      - 前台可见时用青菱形实测回充边沿自动对齐清零零漂移，后台切人期间按真实时间推演；
      - 连按 E 节奏弧周期 CAST_STEP_S = 0.400s (对齐 7.x ElementalArt_AS canDoSkillStart=0.08 实战连按节拍),
        且从按下 E 键瞬间立即起转，不再等待 0.262s 菱形熄灭延迟。
    """
    CD_PER_CHARGE_S = 4.000
    MAX_CHARGES = 3
    CAST_STEP_S = 0.500  # 统一以实测连点器最短节奏 0.50s (38.83->39.33) 为准

    def __init__(self):
        self.ready_charges = self.MAX_CHARGES
        self.cd_queue = []  # 前端正在倒计时的一格在前
        self.cast_beat_rem_s = 0.0
        self.cast_beat_total_s = self.CAST_STEP_S
        self._last_sync_cnt = None

    def reset(self):
        self.ready_charges = self.MAX_CHARGES
        self.cd_queue = []
        self.cast_beat_rem_s = 0.0
        self.cast_beat_total_s = self.CAST_STEP_S
        self._last_sync_cnt = None

    def start_beat(self, elapsed_s: float = 0.0):
        """按 0.50s 标准连放节拍启动中心白色节奏弧"""
        self.cast_beat_total_s = self.CAST_STEP_S
        self.cast_beat_rem_s = max(0.0, self.CAST_STEP_S - max(0.0, elapsed_s))

    def consume_one(self, initial_elapsed_s: float = 0.0):
        """释放 1 次 E 消耗 1 格充能"""
        if self.ready_charges > 0:
            self.ready_charges -= 1
        if len(self.cd_queue) < self.MAX_CHARGES:
            rem_cd = max(0.05, self.CD_PER_CHARGE_S - max(0.0, initial_elapsed_s))
            self.cd_queue.append(rem_cd)
        self.ready_charges = max(0, self.MAX_CHARGES - len(self.cd_queue))

    def sync_observed(self, raw_cnt: int):
        """八重在场时用实测青菱形回充数量做无漂移校准"""
        if raw_cnt < 0 or raw_cnt > self.MAX_CHARGES:
            return
        if raw_cnt == self.MAX_CHARGES:
            self.ready_charges = self.MAX_CHARGES
            self.cd_queue.clear()
        elif raw_cnt > self.ready_charges:
            diff = raw_cnt - self.ready_charges
            for _ in range(diff):
                if self.cd_queue:
                    self.cd_queue.pop(0)
            self.ready_charges = max(0, self.MAX_CHARGES - len(self.cd_queue))
        elif self._last_sync_cnt is None and raw_cnt < self.ready_charges:
            # 首次挂载游戏时若神子本身不满 3 格，初始化队列长度避免虚高
            missing = self.MAX_CHARGES - raw_cnt
            while len(self.cd_queue) < missing:
                self.cd_queue.append(self.CD_PER_CHARGE_S)
            self.ready_charges = max(0, self.MAX_CHARGES - len(self.cd_queue))
        self._last_sync_cnt = raw_cnt

    def step_frame(self, ft_s: float):
        if ft_s <= 0.0:
            return
        if self.cast_beat_rem_s > 0.0:
            self.cast_beat_rem_s = max(0.0, self.cast_beat_rem_s - ft_s)

        rem = ft_s
        while rem > 0.0 and self.cd_queue:
            if self.cd_queue[0] > rem:
                self.cd_queue[0] -= rem
                rem = 0.0
            else:
                rem -= self.cd_queue[0]
                self.cd_queue.pop(0)
        self.ready_charges = max(0, self.MAX_CHARGES - len(self.cd_queue))

    def get_cd_to_full_3(self) -> float:
        """返回距离攒满 3 格 E 充能还差的总秒数"""
        if self.ready_charges >= self.MAX_CHARGES or not self.cd_queue:
            return 0.0
        # 队列最前端是当前正在倒计时的一格，后续每多缺 1 格完整加 4.0s
        return self.cd_queue[0] + float(len(self.cd_queue) - 1) * self.CD_PER_CHARGE_S

    def can_finish_3e_by(self, cycle_rem_s: float) -> bool:
        """
        零透支严格判定: 本轮结束时 3 格 E 充能必须已经 100% 全部转好 (cd_to_full_3 <= cycle_rem_s),
        彻底杜绝“亮着却差零点几秒按不出第 3 个 E”的坑人虚亮。
        """
        return self.get_cd_to_full_3() <= max(0.0, cycle_rem_s)

    def get_beat_progress(self) -> float:
        """返回 [0.0, 1.0] 连放 E 节奏弧剩余进度 (刚放完=1.0 -> 下一拍就绪=0.0)"""
        if self.cast_beat_rem_s <= 0.0:
            return 0.0
        return max(0.0, min(1.0, self.cast_beat_rem_s / max(0.1, self.cast_beat_total_s)))


# ==================== Win32 只读 3 菱形充能格视觉核验器 (防狂按E/未放出误触发) ====================
class ChargeVisualVerifier:
    """
    通过单次原子 BitBlt 读取 E 图标上方 3 颗青色充能菱形 (◆ ◆ ◆):
      - 经 60.mp4/116.mp4/280.mp4 (2560x1600) 实测:
        * 3 颗菱形精确中心: (2245, 1437), (2265, 1431), (2286, 1437)
        * 亮起纯青色 RGB ≈ (0, 200, 252) (B-R ≈ +252)
        * 熄灭中性灰 RGB ≈ (149, 149, 146) (B-R ≈ -3)
        * 真正放出 E 后约 0.250s (60:+0.266s / 116:+0.250s / 280:+0.241s) 菱形精确减 1
      - 每颗菱形采用 5 点十字核验 (中心及 ±2px，≥2/5 命即亮)，免疫 ±2px 偏移与白闪特效。
      - 若截屏不可用 (锁屏/独占全屏)，返回 -1 由调用方自动降级至纯按键防抖模式。
    """
    REF_SCREEN = (2560, 1600)
    REF_COORDS = [(2245, 1437), (2265, 1431), (2286, 1437)]
    CROSS_OFFSETS = ((0, 0), (-2, 0), (2, 0), (0, -2), (0, 2))

    def __init__(self, config_path: str = CHARGE_CONFIG_PATH):
        self.config_path = config_path
        self.coords = []
        self.load()
        self.enabled = (len(self.coords) == 3)
        self._gdi_w = 0
        self._gdi_h = 0
        self._memdc = None
        self._hbmp = None
        self._bmi = None
        self._buf = None
        self._cbuf = None

    def _release_gdi(self):
        self._cbuf = None
        self._buf = None
        if self._hbmp:
            gdi32.DeleteObject(self._hbmp)
            self._hbmp = None
        if self._memdc:
            gdi32.DeleteDC(self._memdc)
            self._memdc = None
        self._gdi_w = 0
        self._gdi_h = 0

    def __del__(self):
        try:
            self._release_gdi()
        except Exception:
            pass

    @classmethod
    def default_coords_for_screen(cls):
        sw = user32.GetSystemMetrics(0) or cls.REF_SCREEN[0]
        sh = user32.GetSystemMetrics(1) or cls.REF_SCREEN[1]
        # 原神右下角技能栏按高度等比缩放并锚定右下角 (兼容 16:9 1080p/2K/4K 与 16:10 1600p)
        s = sh / float(cls.REF_SCREEN[1])
        return [
            (
                int(round(sw - (cls.REF_SCREEN[0] - x) * s)),
                int(round(sh - (cls.REF_SCREEN[1] - y) * s)),
            )
            for x, y in cls.REF_COORDS
        ]

    def load(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                pts = raw if isinstance(raw, list) else raw.get("coords", [])
                if isinstance(pts, list) and len(pts) == 3:
                    self.coords = [(int(p[0]), int(p[1])) for p in pts]
                    return
            except Exception:
                pass
        self.coords = self.default_coords_for_screen()

    def save(self):
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.coords, f, ensure_ascii=False)
        except Exception:
            pass

    @staticmethod
    def get_cursor_pos():
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    @staticmethod
    def _is_cyan_rgb(r: int, g: int, b: int) -> bool:
        """精准匹配原神多段充能纯青色菱形 (0,200,252)，过滤白闪/草地/灰底/桌面浅蓝"""
        return b >= 195 and g >= 155 and r <= 60 and (b - r) >= 135

    @staticmethod
    def _is_odette_e2_blue_rgb(r: int, g: int, b: int) -> bool:
        """匹配奥黛塔 E1 释放后独有的双人舞亮蓝 E2 图标 (实测 E2=1.000 vs 八重/E1/CD=0.000)"""
        return b >= 145 and (b - r) >= 35

    def _compute_e_icon_box(self):
        """由 3 颗菱形中心几何自适应推算下方 E 技能图标采样框 (2560x1600 -> 2235..2295, 1455..1515)"""
        cx = sum(p[0] for p in self.coords) / 3.0
        cy_dia = sum(p[1] for p in self.coords) / 3.0
        span_x = abs(self.coords[2][0] - self.coords[0][0])
        scale = max(0.5, span_x / 41.0)
        ix0 = int(round(cx - 30.0 * scale))
        ix1 = int(round(cx + 30.0 * scale))
        iy0 = int(round(cy_dia + 20.0 * scale))
        iy1 = int(round(cy_dia + 80.0 * scale))
        return ix0, iy0, ix1, iy1

    def sample_hud_state(self):
        """
        单次原子 BitBlt 同时读取:
          - lit_diamonds: 0..3 (八重 3 颗纯青充能菱形)
          - odette_blue_ratio: 0.0..1.0 (奥黛塔 E1->E2 双人舞亮蓝图标覆盖率)
        若截屏不可用返回 (-1, -1.0)。
        """
        if len(self.coords) != 3:
            return -1, -1.0

        ix0, iy0, ix1, iy1 = self._compute_e_icon_box()
        pad = 4
        min_x = max(0, min(min(p[0] for p in self.coords) - pad, ix0))
        max_x = max(max(p[0] for p in self.coords) + pad, ix1)
        min_y = max(0, min(min(p[1] for p in self.coords) - pad, iy0))
        max_y = max(max(p[1] for p in self.coords) + pad, iy1)
        w = max_x - min_x + 1
        h = max_y - min_y + 1
        if w <= 0 or h <= 0 or w > 512 or h > 512:
            return -1, -1.0

        hdc = user32.GetDC(0)
        if not hdc:
            return -1, -1.0
        try:
            if (w != self._gdi_w) or (h != self._gdi_h) or (not self._memdc) or (not self._hbmp):
                self._release_gdi()
                memdc = gdi32.CreateCompatibleDC(hdc)
                if not memdc:
                    return -1, -1.0
                hbmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
                if not hbmp:
                    gdi32.DeleteDC(memdc)
                    return -1, -1.0
                self._memdc = memdc
                self._hbmp = hbmp
                self._gdi_w = w
                self._gdi_h = h
                self._bmi = BITMAPINFOHEADER(
                    biSize=40,
                    biWidth=w,
                    biHeight=-h,
                    biPlanes=1,
                    biBitCount=32,
                    biCompression=0,
                )
                self._buf = bytearray(w * h * 4)
                self._cbuf = (ctypes.c_ubyte * (w * h * 4)).from_buffer(self._buf)

            prev_obj = gdi32.SelectObject(self._memdc, self._hbmp)
            ok_blt = gdi32.BitBlt(self._memdc, 0, 0, w, h, hdc, min_x, min_y, SRCCOPY)
            if prev_obj:
                gdi32.SelectObject(self._memdc, prev_obj)
            if not ok_blt:
                return -1, -1.0

            if gdi32.GetDIBits(hdc, self._hbmp, 0, h, self._cbuf, ctypes.byref(self._bmi), 0) != h:
                return -1, -1.0

            buf = self._buf
            lit = 0
            for cx, cy in self.coords:
                hits = 0
                for ox, oy in self.CROSS_OFFSETS:
                    lx = cx + ox - min_x
                    ly = cy + oy - min_y
                    off = (ly * w + lx) * 4
                    b, g, r = buf[off], buf[off + 1], buf[off + 2]
                    if self._is_cyan_rgb(r, g, b):
                        hits += 1
                if hits >= 2:
                    lit += 1

            # 每 3px 采样 E 图标框 (~400 点，极低开销)，检测奥黛塔 E1->E2 亮蓝图标
            blue_hits = 0
            blue_tot = 0
            ly0 = max(0, iy0 - min_y)
            ly1 = min(h, iy1 - min_y)
            lx0 = max(0, ix0 - min_x)
            lx1 = min(w, ix1 - min_x)
            stride = w * 4
            for ly in range(ly0, ly1, 3):
                row_off = ly * stride
                for lx in range(lx0, lx1, 3):
                    off = row_off + lx * 4
                    b, g, r = buf[off], buf[off + 1], buf[off + 2]
                    blue_tot += 1
                    if self._is_odette_e2_blue_rgb(r, g, b):
                        blue_hits += 1
            blue_ratio = blue_hits / float(max(1, blue_tot))
            return lit, blue_ratio
        except Exception:
            self._release_gdi()
            return -1, -1.0
        finally:
            user32.ReleaseDC(0, hdc)

    def count_available_charges(self) -> int:
        lit, _ = self.sample_hud_state()
        return lit


class ChargeDropTrigger:
    """
    非阻塞连续充能格跳变状态机 (彻底免疫狂按 E、冷却/受击/攀爬/大招中未放出 E):
      - 仅当连续 2 次采样确认充能菱形精确减 1 (3->2, 2->1, 1->0)
        且近期 0.65s 内按过 E、距上次放柱 >= 0.36s、非刚切人离场时触发放柱；
      - 触发后自动回补 0.262s (实测隐没到菱形熄灭 0.252s + 2帧确认 0.010s)，首击仍零误差对齐 1.750s。
    """
    COMPENSATE_FROM_VANISH_S = 0.262
    E_WINDOW_S = 0.65
    MIN_CAST_INTERVAL_S = 0.36
    SWAP_GUARD_S = 0.35
    CONFIRM_TICKS = 2

    def __init__(self):
        self.reset()

    def reset(self):
        self.stable_cnt = None
        self.pending_cnt = None
        self.pending_streak = 0
        self.last_e_press_t = -999.0
        self.last_swap_t = -999.0
        self.last_trigger_t = -999.0

    def note_e_press(self, now: float):
        self.last_e_press_t = now

    def note_swap(self, now: float):
        self.last_swap_t = now

    def update(self, raw_cnt: int, now: float, slot_allowed: bool = True):
        """喂入当前采样到的充能格数 (0..3)，返回 (triggered, initial_elapsed_s, from_vanish)"""
        if raw_cnt < 0:
            self.pending_cnt = None
            self.pending_streak = 0
            return False, 0.0, False

        if self.stable_cnt is None:
            self.stable_cnt = raw_cnt
            self.pending_cnt = raw_cnt
            self.pending_streak = self.CONFIRM_TICKS
            return False, 0.0, False

        if raw_cnt == self.pending_cnt:
            self.pending_streak += 1
        else:
            self.pending_cnt = raw_cnt
            self.pending_streak = 1

        if self.pending_streak < self.CONFIRM_TICKS or raw_cnt == self.stable_cnt:
            return False, 0.0, False

        prev_cnt = self.stable_cnt
        self.stable_cnt = raw_cnt

        # 精确减 1 才是真实消耗 1 次 E 充能 (切人离场 3->0 / 2->0 或充能回满 +1 均不触发)
        # 仅当切人键晚于最近一次按 E 时才视为切下场离场 (允许先按 1 切上八重再立刻用最后 1 格充能放 E)
        if raw_cnt == prev_cnt - 1:
            e_recent = (now - self.last_e_press_t) <= self.E_WINDOW_S
            interval_ok = (now - self.last_trigger_t) >= self.MIN_CAST_INTERVAL_S
            swap_after_e = (self.last_swap_t >= self.last_e_press_t) and ((now - self.last_swap_t) < self.SWAP_GUARD_S)
            not_swapping_off = (raw_cnt > 0) or (not swap_after_e)
            if slot_allowed and e_recent and interval_ok and not_swapping_off:
                self.last_trigger_t = now
                return True, self.COMPENSATE_FROM_VANISH_S, True

        return False, 0.0, False


class OdetteE1Trigger:
    """
    奥黛塔 E1 全自动无槽位识别状态机 (零依赖几号位):
      - 仅当连续 2 帧确认 E 图标亮蓝覆盖率从 False 跃升为 True (>= 0.45)
        且上方无青色充能菱形 (lit == 0)、近期 0.70s 内按过 E (适配 355ms 高延迟) 且按 E 晚于切人键时触发；
      - 按 E2 双人舞是亮蓝->灰(下降沿)、切回未用完的 E2 窗口无按 E 动作，均 100% 免疫不误重置。
    """
    BLUE_RATIO_THR = 0.45
    E_WINDOW_S = 0.70
    MIN_E1_INTERVAL_S = 1.50
    CONFIRM_TICKS = 2

    def __init__(self, comp_s: float = ODETTE_CFG.e1_blue_comp_s):
        self.comp_s = comp_s
        self.reset()

    def reset(self):
        self.stable_blue = None
        self.pending_blue = None
        self.pending_streak = 0
        self.last_e_press_t = -999.0
        self.last_swap_t = -999.0
        self.last_trigger_t = -999.0

    def note_e_press(self, now: float):
        self.last_e_press_t = now

    def note_swap(self, now: float):
        self.last_swap_t = now

    def update(self, lit_diamonds: int, blue_ratio: float, now: float):
        """返回 (triggered, initial_elapsed_s)"""
        if lit_diamonds < 0 or blue_ratio < 0.0:
            self.pending_blue = None
            self.pending_streak = 0
            return False, 0.0

        is_blue = (lit_diamonds == 0) and (blue_ratio >= self.BLUE_RATIO_THR)
        if self.stable_blue is None:
            self.stable_blue = is_blue
            self.pending_blue = is_blue
            self.pending_streak = self.CONFIRM_TICKS
            return False, 0.0

        if is_blue == self.pending_blue:
            self.pending_streak += 1
        else:
            self.pending_blue = is_blue
            self.pending_streak = 1

        if self.pending_streak < self.CONFIRM_TICKS or is_blue == self.stable_blue:
            return False, 0.0

        prev_blue = self.stable_blue
        self.stable_blue = is_blue

        # 仅在 False -> True 上升沿且 E 按下晚于切人键时判定为真·释放奥黛塔 E1
        if (not prev_blue) and is_blue:
            e_recent = (now - self.last_e_press_t) <= self.E_WINDOW_S
            e_after_swap = (self.last_e_press_t > self.last_swap_t)
            interval_ok = (now - self.last_trigger_t) >= self.MIN_E1_INTERVAL_S
            if e_recent and e_after_swap and interval_ok:
                self.last_trigger_t = now
                return True, self.comp_s

        return False, 0.0


def _build_chime_wav_bytes(freq_hz: float = 1320.0, dur_ms: int = 90, volume: float = 0.75) -> bytes:
    """在内存中生成极轻量 PCM WAV 提示音 (直走系统主音频输出/耳机音箱, 解决部分 Win10/11 winsound.Beep 静音问题)"""
    sr = 22050
    n_samples = max(1, int(sr * dur_ms / 1000.0))
    fade = max(1, int(sr * 0.008))
    pcm = bytearray()
    for i in range(n_samples):
        env = 1.0
        if i < fade:
            env = i / float(fade)
        elif i > n_samples - fade:
            env = (n_samples - i) / float(fade)
        t = i / float(sr)
        # 主音 + 轻五度泛音，清脆不刺耳且能穿透游戏音效
        val = (0.75 * math.sin(2.0 * math.pi * freq_hz * t) + 0.25 * math.sin(2.0 * math.pi * (freq_hz * 1.5) * t)) * env * volume
        s16 = max(-32767, min(32767, int(val * 32767.0)))
        pcm.extend(struct.pack("<h", s16))
    data_sz = len(pcm)
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_sz, b"WAVE",
        b"fmt ", 16, 1, 1, sr, sr * 2, 2, 16,
        b"data", data_sz,
    )
    return hdr + bytes(pcm)


def _make_annular_sector(xc: float, yc: float, r_in: float, r_out: float, start_deg_qt: float, sweep_deg_qt: float) -> QPainterPath:
    """生成圆环扇形 QPainterPath (Qt 角度制: 0°=3点, 正逆时针, sweep<0 为顺时针)"""
    path = QPainterPath()
    rect_out = QRectF(xc - r_out, yc - r_out, r_out * 2.0, r_out * 2.0)
    rect_in = QRectF(xc - r_in, yc - r_in, r_in * 2.0, r_in * 2.0)
    path.arcMoveTo(rect_out, start_deg_qt)
    path.arcTo(rect_out, start_deg_qt, sweep_deg_qt)
    path.arcTo(rect_in, start_deg_qt + sweep_deg_qt, -sweep_deg_qt)
    path.closeSubpath()
    return path


# ==================== 跨线程信号桥 ====================
class HotkeySignals(QObject):
    plant_totem_signal = pyqtSignal(float, bool)
    sync_yae_diamonds_signal = pyqtSignal(int)
    e_beat_signal = pyqtSignal()
    odette_e1_signal = pyqtSignal(float)
    odette_burst_signal = pyqtSignal()
    vv_trigger_signal = pyqtSignal(float)
    clear_all_signal = pyqtSignal()
    calibrate_step_signal = pyqtSignal()
    toggle_mode_signal = pyqtSignal()



def _detect_default_lang() -> str:
    try:
        lcid = int(kernel32.GetUserDefaultUILanguage()) & 0xFFFF
        if (lcid & 0x03FF) == 0x0004:  # Chinese (Simplified / Traditional)
            return "zh"
    except Exception:
        pass
    return "en"

# ==================== 神子紫三叶 × 奥黛塔核辐射冰蓝三扇极简 HUD ====================
class RadialFanOverlay(QWidget):
    # 八重神子紫调色板 (#140c24 / #1e1338 / #8b5cf6 / #a855f7 / #c084fc / #d8b4fe)
    COL_CORE_BG = QColor(20, 12, 36, 245)       # #140c24
    COL_SLOT_EMPTY_BG = QColor(20, 12, 36, 185) # #140c24
    COL_SLOT_EMPTY_BD = QColor(76, 45, 130, 155)
    COL_SLOT_ACT_BG = QColor(30, 19, 56, 220)   # #1e1338
    COL_BORDER = QColor(139, 92, 246, 235)      # #8b5cf6
    COL_BORDER_SAFE = QColor(216, 180, 254, 255)# #d8b4fe (进入 0.25s 安全顶柱窗)
    COL_FILL = QColor(168, 85, 247, 235)        # #a855f7
    COL_FILL_SAFE = QColor(192, 132, 252, 245)  # #c084fc (柔和提亮可安全顶柱)
    COL_TICK_SAFE = QColor(216, 180, 254, 165)  # #d8b4fe (0.25s 顶柱刻度细线)
    COL_TIP_ATTACH = QColor(216, 180, 254, 255) # #d8b4fe (下一击触发雷附着)
    COL_TIP_NORMAL = QColor(139, 92, 246, 230)  # #8b5cf6 (常态无附着)
    COL_TIP_EMPTY = QColor(59, 38, 94, 150)
    COL_TEXT_MAIN = QColor(216, 180, 254, 255)  # #d8b4fe
    COL_TEXT_SUB = QColor(237, 233, 254, 245)   # #ede9fe
    COL_PILL_BG = QColor(20, 12, 36, 230)

    # 奥黛塔核辐射冰蓝三扇调色板 (仅在奥黛塔联动开启且舞伴在场时点亮)
    COL_ICE_IDLE_BG = QColor(14, 30, 52, 42)
    COL_ICE_IDLE_BD = QColor(56, 189, 248, 38)
    COL_ICE_TRACK_BG = QColor(14, 30, 52, 185)  # #0e1e34
    COL_ICE_TRACK_BD = QColor(56, 189, 248, 120)
    COL_ICE_FILL = QColor(56, 189, 248, 195)    # #38bdf8 (安全扩雷倒计时)
    COL_ICE_BORDER = QColor(125, 211, 252, 215) # #7dd3fc
    COL_ICE_WARN_FILL = QColor(186, 230, 253, 240) # #bae6fd (最后 0.5s 即将挂冰消雷)
    COL_ICE_WARN_BD = QColor(224, 242, 254, 255)   # #e0f2fe
    COL_ICE_TEXT = QColor(224, 242, 254, 245)

    def __init__(self):
        super().__init__()

        self.base_ui_size = 260
        gx, gy, gw, gh = self._get_screen_geometry()
        ui_scale = max(0.55, min(2.20, gh / 1600.0))
        self.ui_size = int(round(self.base_ui_size * ui_scale))
        self.resize(self.ui_size, self.ui_size)

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.no_rtss_fps = 60.0  # 萌新无 RTSS 默认按原版 60 帧精确运行
        self.engine = YaeCombatEngine(YAE_CFG)
        self.yae_charges = YaeChargeTracker()
        self.odette = OdettePartnerEngine(ODETTE_CFG)
        self.vv_timer = VVShredTimer()
        self.rtss = RTSSFrameStream(default_fps=self.no_rtss_fps)
        self.verifier = ChargeVisualVerifier()
        self.charge_trigger = ChargeDropTrigger()
        self.odette_trigger = OdetteE1Trigger()
        self.calibrating_pts = []

        self.current_fps = self.no_rtss_fps
        self.eff_ratio = get_timer_ratio(self.no_rtss_fps)
        self.minimal_mode = False  # 默认回归原本核辐射三叶完整版 (右键或 Alt+M 可切极简双灯)
        self.yae_pre_cue_s = 0.40  # 极简纯灯提前亮灯窗
        self.trefoil_pink_cue_s = 0.12  # 三叶模式暗紫->亮粉提前攻击提示窗 (0.12s 紧贴真实落雷)
        self.beep_on_yae_safe = False
        self._last_yae_safe_state = False
        self.beep_on_odette_hit = True
        self._last_odette_beep_perf = -999.0
        self._odette_chime_path = os.path.join(BASE_DIR, "_odette_chime.wav")
        self._yae_chime_path = os.path.join(BASE_DIR, "_yae_chime.wav")
        try:
            if not os.path.exists(self._odette_chime_path):
                with open(self._odette_chime_path, "wb") as f:
                    f.write(_build_chime_wav_bytes(1320.0, 95, 0.85))
            if not os.path.exists(self._yae_chime_path):
                with open(self._yae_chime_path, "wb") as f:
                    f.write(_build_chime_wav_bytes(988.0, 45, 0.45))
        except Exception:
            self._odette_chime_path = ""
            self._yae_chime_path = ""
        self._last_render_perf = 0.0
        self._last_painted_fps_int = -1
        self._was_active_visual = True
        self._force_render = True

        self._font_pill = QFont("Microsoft YaHei")
        self._font_pill.setPixelSize(11)
        self._font_pill.setBold(True)
        self._font_fps_min = QFont("Consolas")
        self._font_fps_min.setPixelSize(13)
        self._font_fps_min.setBold(True)
        self._font_fps_trefoil = QFont("Consolas")
        self._font_fps_trefoil.setPixelSize(22)
        self._font_fps_trefoil.setBold(True)
        self._font_ice = QFont("Consolas")
        self._font_ice.setPixelSize(12)
        self._font_ice.setBold(True)
        self._font_sub = QFont("Consolas")
        self._font_sub.setPixelSize(11)
        self._font_sub.setBold(True)

        xc0 = self.base_ui_size / 2.0
        yc0 = self.base_ui_size / 2.0
        self._valley_track_paths = tuple(
            _make_annular_sector(xc0, yc0, 36.0, 68.0, s_deg, -62.0)
            for s_deg in (61.0, -59.0, 181.0)
        )
        self.slot_lock = False
        self.yae_slot = 1
        self.odette_enabled = True
        self.odette_slot = 0  # 0=仅全自动蓝图标识别E1; 1..4=额外绑定Q续杯栏位
        self.anemo_slot = 4   # 风套(砂糖)所在队伍栏位 (默认 4 号位，按 E/Q 启动 10s 风套倒计时；0=关闭)
        self.current_slot = 1
        self.q_destroys_totems = False  # 7.x 强化 Q 不删柱，切 14.5s 基础模式时同步开启
        self.last_e_time = 0.0
        self.last_vv_press_time = 0.0
        self.pos_ratio = None  # (center_x_ratio, center_y_ratio) 按屏幕比例记忆位置

        # 帧率来源模式: "rtss"=直读RTSS实时帧流 | "fixed"=手动指定固定FPS
        # 固定模式下支持区分 "external"(外部锁: RTSS/显卡驱动 无偏移) 与 "internal"(内部锁: 游戏内/解锁器 -0.1ms偏移)
        self.lang = _detect_default_lang()
        self.fps_source = "rtss"
        self.fixed_fps = 120.0
        self.fixed_lock_type = "external"

        self.load_settings()
        self._refresh_fixed_fps_cache()
        self.rtss.display_fps = self.no_rtss_fps
        if self.fps_source == "fixed":
            self.current_fps = self._fixed_eff_fps
            self.eff_ratio = self._fixed_eff_ratio
        else:
            self.current_fps = self.no_rtss_fps
            self.eff_ratio = get_timer_ratio(self.no_rtss_fps)
        self.apply_saved_position()

        self.notice_text = ""
        self.notice_timer = 0.0
        self.drag_position = QPoint()

        self.signals = HotkeySignals()
        self.signals.plant_totem_signal.connect(self.on_plant_totem)
        self.signals.sync_yae_diamonds_signal.connect(self.on_sync_yae_diamonds)
        self.signals.e_beat_signal.connect(self.on_e_beat)
        self.signals.odette_e1_signal.connect(self.on_odette_e1)
        self.signals.odette_burst_signal.connect(self.on_odette_burst)
        self.signals.vv_trigger_signal.connect(self.on_vv_trigger)
        self.signals.clear_all_signal.connect(self.on_clear_all)
        self.signals.calibrate_step_signal.connect(self.on_calibrate_step)
        self.signals.toggle_mode_signal.connect(self.on_toggle_minimal_mode)

        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass

        now = time.perf_counter()
        self.last_tick_perf = now
        self.last_rtss_frame_perf = now
        self.fallback_accum_s = 0.0

        self.render_timer = QTimer(self)
        self.render_timer.setTimerType(Qt.PreciseTimer)
        self.render_timer.timeout.connect(self.on_tick)
        self.render_timer.start(8)

        self.running = True
        self.hotkey_thread = threading.Thread(target=self.hotkey_worker, daemon=True)
        self.hotkey_thread.start()

    # ---------------- 核心逐帧同步主循环 ----------------
    def on_tick(self):
        now = time.perf_counter()
        dt_wall = min(0.500, max(0.0005, now - self.last_tick_perf))
        self.last_tick_perf = now

        if self.notice_timer > 0.0:
            self.notice_timer = max(0.0, self.notice_timer - dt_wall)

        odette_hit_now = False
        if self.fps_source == "fixed":
            eff_fps = self._fixed_eff_fps
            ft_s = self._fixed_ft_s
            k_ms = self._fixed_k_ms
            self.current_fps = eff_fps
            self.eff_ratio = self._fixed_eff_ratio
            self.fallback_accum_s += dt_wall
            while self.fallback_accum_s >= ft_s:
                self.fallback_accum_s -= ft_s
                self.engine.step_frame(ft_s, k_ms)
                self.yae_charges.step_frame(ft_s)
                if "CRYO_HIT" in self.odette.step_frame(ft_s):
                    odette_hit_now = True
                self.vv_timer.step_frame(ft_s)
        else:
            new_frames, game_found, disp_fps = self.rtss.poll_new_frames()
            self.current_fps = disp_fps
            self.eff_ratio = self.rtss.get_effective_ratio()

            if new_frames:
                self.last_rtss_frame_perf = now
                self.fallback_accum_s = 0.0
                for ft_us, k_ms in new_frames:
                    ft_s_real = ft_us * 1e-6
                    self.engine.step_frame(ft_s_real, k_ms)
                    self.yae_charges.step_frame(ft_s_real)
                    if "CRYO_HIT" in self.odette.step_frame(ft_s_real):
                        odette_hit_now = True
                    self.vv_timer.step_frame(ft_s_real)
            else:
                if (not game_found) or ((now - self.last_rtss_frame_perf) > 0.100):
                    fps = max(20.0, min(2000.0, self.current_fps))
                    ft_s = 1.0 / fps
                    k_ms = frame_step_k_ms(1000.0 / fps)
                    self.fallback_accum_s += dt_wall
                    while self.fallback_accum_s >= ft_s:
                        self.fallback_accum_s -= ft_s
                        self.engine.step_frame(ft_s, k_ms)
                        self.yae_charges.step_frame(ft_s)
                        if "CRYO_HIT" in self.odette.step_frame(ft_s):
                            odette_hit_now = True
                        self.vv_timer.step_frame(ft_s)

        if odette_hit_now and self.odette_enabled and self.beep_on_odette_hit:
            if (now - self._last_odette_beep_perf) > 0.25:
                self._last_odette_beep_perf = now
                self._play_odette_cue()

        # 逻辑 125Hz 全速步进，渲染层解耦：活跃态节流至 ~60Hz，闲置态仅在 FPS 整数变化或刚转静时重绘
        has_active_visual = (
            bool(self.engine.active_queue)
            or self.odette.active
            or self.vv_timer.active
            or (self.notice_timer > 0.0)
            or bool(self.calibrating_pts)
            or (self.yae_charges.cast_beat_rem_s > 0.0)
            or (self.yae_charges.ready_charges < 3)
        )
        fps_int = max(1, min(2500, int(round(self.current_fps))))
        need_paint = False
        if self._force_render:
            need_paint = True
            self._force_render = False
        elif has_active_visual:
            if (now - self._last_render_perf) >= 0.0155:
                need_paint = True
        elif self._was_active_visual or (fps_int != self._last_painted_fps_int):
            need_paint = True

        self._was_active_visual = has_active_visual
        if need_paint:
            self._last_render_perf = now
            self._last_painted_fps_int = fps_int
            self.update()

    # ---------------- 事件槽函数 ----------------
    # ---------------- 屏幕比例自适应与设置持久化记忆 ----------------
    def _get_screen_geometry(self):
        try:
            scr = QApplication.primaryScreen()
            if scr is not None:
                geo = scr.geometry()
                return geo.x(), geo.y(), max(320, geo.width()), max(240, geo.height())
        except Exception:
            pass
        sw = user32.GetSystemMetrics(0) or 1920
        sh = user32.GetSystemMetrics(1) or 1080
        return 0, 0, sw, sh

    def apply_saved_position(self):
        gx, gy, gw, gh = self._get_screen_geometry()
        if isinstance(self.pos_ratio, (list, tuple)) and len(self.pos_ratio) == 2:
            try:
                rx = max(0.05, min(0.95, float(self.pos_ratio[0])))
                ry = max(0.05, min(0.95, float(self.pos_ratio[1])))
                x = int(round(gx + rx * gw - self.ui_size / 2.0))
                y = int(round(gy + ry * gh - self.ui_size / 2.0))
                x = max(gx, min(gx + gw - self.ui_size, x))
                y = max(gy, min(gy + gh - self.ui_size, y))
                self.move(x, y)
                return
            except Exception:
                pass
        self.center_on_screen(save=False)

    def _capture_pos_ratio(self):
        gx, gy, gw, gh = self._get_screen_geometry()
        geo = self.frameGeometry()
        cx = (geo.x() + self.ui_size / 2.0 - gx) / float(gw)
        cy = (geo.y() + self.ui_size / 2.0 - gy) / float(gh)
        self.pos_ratio = [round(cx, 5), round(cy, 5)]

    def load_settings(self):
        if not os.path.exists(SETTINGS_PATH):
            return
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if not isinstance(cfg, dict):
                return
            if "minimal_mode" in cfg:
                self.minimal_mode = bool(cfg["minimal_mode"])
            if "beep_on_yae_safe" in cfg:
                self.beep_on_yae_safe = bool(cfg["beep_on_yae_safe"])
            if "beep_on_odette_hit" in cfg:
                self.beep_on_odette_hit = bool(cfg["beep_on_odette_hit"])
            if "enhanced_7x_enabled" in cfg:
                self.engine.enhanced_7x_enabled = bool(cfg["enhanced_7x_enabled"])
                self.q_destroys_totems = not self.engine.enhanced_7x_enabled
            if "slot_lock" in cfg:
                self.slot_lock = bool(cfg["slot_lock"])
            if "yae_slot" in cfg and int(cfg["yae_slot"]) in (1, 2, 3, 4):
                self.yae_slot = int(cfg["yae_slot"])
            if "odette_enabled" in cfg:
                self.odette_enabled = bool(cfg["odette_enabled"])
            if "odette_slot" in cfg and int(cfg["odette_slot"]) in (0, 1, 2, 3, 4):
                self.odette_slot = int(cfg["odette_slot"])
            if "anemo_slot" in cfg and int(cfg["anemo_slot"]) in (0, 1, 2, 3, 4):
                self.anemo_slot = int(cfg["anemo_slot"])
            if "no_rtss_fps" in cfg:
                fps_v = float(cfg["no_rtss_fps"])
                if 30.0 <= fps_v <= 500.0:
                    self.no_rtss_fps = fps_v
            if "verifier_enabled" in cfg:
                self.verifier.enabled = bool(cfg["verifier_enabled"])
            if cfg.get("fps_source") in ("rtss", "fixed"):
                self.fps_source = cfg["fps_source"]
            if "fixed_fps" in cfg:
                ff = float(cfg["fixed_fps"])
                if 20.0 <= ff <= 1666.0:
                    self.fixed_fps = ff
            if cfg.get("lang") in ("zh", "en"):
                self.lang = cfg["lang"]
            if cfg.get("fixed_lock_type") in ("external", "internal"):
                self.fixed_lock_type = cfg["fixed_lock_type"]
            if "pos_ratio" in cfg:
                self.pos_ratio = cfg["pos_ratio"]
        except Exception:
            pass

    def _refresh_fixed_fps_cache(self):
        eff_fps, ft_s, k_ms, ratio = compute_locked_frame_physics(
            self.fixed_fps, self.fixed_lock_type
        )
        self._fixed_eff_fps = eff_fps
        self._fixed_ft_s = ft_s
        self._fixed_k_ms = k_ms
        self._fixed_eff_ratio = ratio

    def _tr(self, zh_text: str, en_text: str) -> str:
        return zh_text if self.lang == "zh" else en_text

    def on_toggle_lang(self):
        self.lang = "en" if self.lang == "zh" else "zh"
        self.save_settings()
        self.show_notice(self._tr("语言已切换为中文", "Language switched to English"), 1.8)

    def _fixed_status_notice(self) -> str:
        if self.fixed_lock_type == "internal":
            return self._tr(
                f"固定内部锁 {self.fixed_fps:g} -> 实效 {self._fixed_eff_fps:.1f} (k={self._fixed_k_ms}ms R={self._fixed_eff_ratio:.3f})",
                f"Internal Cap {self.fixed_fps:g} -> Eff {self._fixed_eff_fps:.1f} (k={self._fixed_k_ms}ms R={self._fixed_eff_ratio:.3f})",
            )
        return self._tr(
            f"固定外部锁 {self.fixed_fps:g} FPS (k={self._fixed_k_ms}ms R={self._fixed_eff_ratio:.3f})",
            f"External Cap {self.fixed_fps:g} FPS (k={self._fixed_k_ms}ms R={self._fixed_eff_ratio:.3f})",
        )

    def save_settings(self):
        try:
            self._capture_pos_ratio()
            data = {
                "pos_ratio": self.pos_ratio,
                "minimal_mode": self.minimal_mode,
                "beep_on_yae_safe": self.beep_on_yae_safe,
                "beep_on_odette_hit": self.beep_on_odette_hit,
                "enhanced_7x_enabled": self.engine.enhanced_7x_enabled,
                "slot_lock": self.slot_lock,
                "yae_slot": self.yae_slot,
                "odette_enabled": self.odette_enabled,
                "odette_slot": self.odette_slot,
                "anemo_slot": self.anemo_slot,
                "no_rtss_fps": self.no_rtss_fps,
                "verifier_enabled": self.verifier.enabled,
                "fps_source": self.fps_source,
                "fixed_fps": self.fixed_fps,
                "fixed_lock_type": self.fixed_lock_type,
                "lang": self.lang,
            }
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def center_on_screen(self, save: bool = True):
        """启动自动或右键一键回到屏幕中上方 (按屏幕比例定位，避开正中心卡鼠标区)"""
        gx, gy, gw, gh = self._get_screen_geometry()
        cx = gx + (gw - self.ui_size) // 2
        cy = gy + (gh - self.ui_size) // 2 - int(round(gh * 0.14))
        self.move(cx, max(gy + 10, cy))
        if save:
            self.save_settings()

    def on_toggle_minimal_mode(self):
        self.minimal_mode = not self.minimal_mode
        self.save_settings()
        self.show_notice(
            self._tr("已切为极简省眼双灯 (只看结论)", "Switched to Minimal Dual-Lamp HUD")
            if self.minimal_mode
            else self._tr("已切为核辐射三叶完整版", "Switched to Full Trefoil HUD"),
            1.8,
        )
        self._force_render = True

    def on_plant_totem(self, verify_delay_s: float = 0.0, from_vanish: bool = False):
        was_idle_beat = (self.yae_charges.cast_beat_rem_s <= 0.05)
        if was_idle_beat:
            self.yae_charges.start_beat(elapsed_s=verify_delay_s)
        self.engine.plant_totem(initial_elapsed_s=verify_delay_s, from_vanish=from_vanish)
        self.yae_charges.consume_one(initial_elapsed_s=verify_delay_s)
        self._force_render = True

    def on_sync_yae_diamonds(self, raw_cnt: int):
        self.yae_charges.sync_observed(raw_cnt)
        self._force_render = True

    def on_e_beat(self):
        if self.yae_charges.ready_charges > 0:
            self.yae_charges.start_beat()
            self._force_render = True

    def on_odette_e1(self, comp_s: float = 0.0):
        if self.odette_enabled:
            self.odette.activate(initial_elapsed_s=comp_s)
            self._force_render = True

    def on_odette_burst(self):
        if self.odette_enabled and self.odette.active:
            self.odette.renew_by_burst()
            self.show_notice(self._tr("奥黛塔 Q 已续满舞伴 (21s)", "Odette Q refreshed partner (21s)"), 1.5)
            self._force_render = True

    def on_vv_trigger(self, windup_s: float = VVShredTimer.CAST_WINDUP_S):
        self.vv_timer.trigger(windup_s=windup_s)
        self._force_render = True

    def on_clear_all(self):
        self.engine.clear_all()
        self.yae_charges.reset()
        self.odette.deactivate()
        self.vv_timer.reset()
        self.charge_trigger.reset()
        self.odette_trigger.reset()
        self.show_notice(self._tr("已重置全部杀生樱与舞伴/风套", "Reset all Totems / Odette / VV"), 1.6)
        self._force_render = True

    def on_calibrate_step(self):
        x, y = self.verifier.get_cursor_pos()
        self.calibrating_pts.append((x, y))
        idx = len(self.calibrating_pts)
        if idx < 3:
            self.show_notice(self._tr(f"校准 {idx}/3: 移至第 {idx + 1} 颗青菱形按 F10", f"Calib {idx}/3: Hover diamond #{idx + 1} & press F10"), 3.5)
        else:
            self.verifier.coords = list(self.calibrating_pts)
            self.verifier.enabled = True
            self.verifier.save()
            self.charge_trigger.reset()
            self.odette_trigger.reset()
            self.calibrating_pts.clear()
            self.show_notice(self._tr("3格青菱形 + 奥黛塔蓝标视觉核验已启用", "Pixel verifier enabled (3 diamonds + E2 blue)"), 2.2)

    def show_notice(self, text: str, duration: float = 2.0):
        self.notice_text = text
        self.notice_timer = duration
        self._force_render = True

    # ---------------- 200Hz 全局异步键态 + 动态 100Hz 视觉双核监控线程 ----------------
    def hotkey_worker(self):
        was_e_down = False
        was_q_down = False
        was_reset_down = False
        was_f10_down = False
        was_test_down = False
        was_od_test_down = False
        was_vv_test_down = False
        was_mode_down = False
        poll_div = 0
        visual_available = False
        last_synced_yae_cnt = -1
        last_beat_t = -999.0
        last_active_input_t = -999.0

        while self.running:
            time.sleep(0.005)
            now = time.perf_counter()

            for s_idx, vk in enumerate((0x31, 0x32, 0x33, 0x34), start=1):
                if user32.GetAsyncKeyState(vk) & 0x8000:
                    if self.current_slot != s_idx:
                        self.current_slot = s_idx
                    self.charge_trigger.note_swap(now)
                    self.odette_trigger.note_swap(now)
                    last_active_input_t = now

            slot_allowed = (not self.slot_lock) or (self.current_slot == self.yae_slot)

            # E 键 (0x45): 非阻塞记录按键时刻，彻底兼容狂按 E / 连点器 与双角色自动识别
            e_state = bool(user32.GetAsyncKeyState(0x45) & 0x8000)
            if e_state:
                last_active_input_t = now
                self.charge_trigger.note_e_press(now)
                self.odette_trigger.note_e_press(now)
                not_other_char = (
                    (self.anemo_slot <= 0 or self.current_slot != self.anemo_slot)
                    and (self.odette_slot <= 0 or self.current_slot != self.odette_slot)
                )
                if (not was_e_down) and slot_allowed and not_other_char and ((now - last_beat_t) > 0.30):
                    last_beat_t = now
                    self.signals.e_beat_signal.emit()

            # 动态视觉核验频率 (5ms 主轮询下):
            #   - 100Hz (每 2 轮 = 10ms): 按 E / 切人后 1.2s 内、校准中、状态机正在确认边沿、或 E 充能即将转好 (<=0.45s)
            #   - 25Hz  (每 8 轮 = 40ms): 其余纯闲置时段，省去 75% 无用 BitBlt 又不拖慢任何判定与回充校准
            poll_div = (poll_div + 1) & 7
            try:
                near_charge_ready = (self.yae_charges.cd_queue[0] <= 0.45)
            except IndexError:
                near_charge_ready = False
            pending_edge = (
                (self.charge_trigger.pending_cnt != self.charge_trigger.stable_cnt)
                or (self.odette_trigger.pending_blue != self.odette_trigger.stable_blue)
            )
            high_rate_visual = (
                ((now - last_active_input_t) <= 1.2)
                or bool(self.calibrating_pts)
                or near_charge_ready
                or pending_edge
            )
            if self.verifier.enabled and len(self.verifier.coords) == 3:
                if (high_rate_visual and ((poll_div & 1) == 0)) or (poll_div == 0):
                    raw_cnt, blue_ratio = self.verifier.sample_hud_state()
                    visual_available = (raw_cnt >= 0)
                    if visual_available:
                        fired, comp_s, from_van = self.charge_trigger.update(
                            raw_cnt, now, slot_allowed=slot_allowed
                        )
                        if fired:
                            self.last_e_time = now
                            self.signals.plant_totem_signal.emit(comp_s, from_van)
                            last_synced_yae_cnt = raw_cnt

                        if (raw_cnt == 3) or (self.current_slot == self.yae_slot):
                            if raw_cnt != last_synced_yae_cnt:
                                last_synced_yae_cnt = raw_cnt
                                self.signals.sync_yae_diamonds_signal.emit(raw_cnt)

                        if self.odette_enabled:
                            od_fired, od_comp = self.odette_trigger.update(raw_cnt, blue_ratio, now)
                            if od_fired:
                                self.signals.odette_e1_signal.emit(od_comp)
            else:
                visual_available = False

            # 若关闭视觉核验或截屏不可用 (如独占全屏)，自动降级为 0.42s 防抖按键触发
            if (not visual_available) and e_state and not was_e_down:
                if slot_allowed and (now - self.last_e_time > 0.42):
                    self.last_e_time = now
                    self.signals.plant_totem_signal.emit(0.0, False)

            # 风套(砂糖) 栏位按 E: 只要在风系栏位按下 E (且 0.8s 内不重复触发), 启动 10s 风套倒计时
            if (self.anemo_slot > 0) and (self.current_slot == self.anemo_slot) and e_state and not was_e_down:
                if (now - self.last_vv_press_time) > 0.80:
                    self.last_vv_press_time = now
                    self.signals.vv_trigger_signal.emit(VVShredTimer.CAST_WINDUP_S)
            was_e_down = e_state

            # Q 键 (0x51): 14.5s 基础模式清柱 + 可选奥黛塔 Q 续满舞伴 (21.0s) + 风套 Q 刷新
            q_state = bool(user32.GetAsyncKeyState(0x51) & 0x8000)
            if q_state and not was_q_down:
                if self.q_destroys_totems and slot_allowed:
                    self.signals.clear_all_signal.emit()
                if self.odette_enabled and self.odette_slot > 0 and self.current_slot == self.odette_slot:
                    self.signals.odette_burst_signal.emit()
                if (self.anemo_slot > 0) and (self.current_slot == self.anemo_slot):
                    if (now - self.last_vv_press_time) > 0.80:
                        self.last_vv_press_time = now
                        self.signals.vv_trigger_signal.emit(VVShredTimer.CAST_WINDUP_S)
            was_q_down = q_state

            # F9 (0x78) 或 Alt+R 重置
            reset_state = bool(
                (user32.GetAsyncKeyState(0x78) & 0x8000)
                or (
                    (user32.GetAsyncKeyState(0x12) & 0x8000)
                    and (user32.GetAsyncKeyState(0x52) & 0x8000)
                )
            )
            if reset_state and not was_reset_down:
                self.signals.clear_all_signal.emit()
            was_reset_down = reset_state

            # F10 (0x79) 3 格坐标采样校准
            f10_state = bool(user32.GetAsyncKeyState(0x79) & 0x8000)
            if f10_state and not was_f10_down:
                self.signals.calibrate_step_signal.emit()
            was_f10_down = f10_state

            # Alt+T 桌面测试放置八重杀生樱
            test_state = bool(
                (user32.GetAsyncKeyState(0x12) & 0x8000)
                and (user32.GetAsyncKeyState(0x54) & 0x8000)
            )
            if test_state and not was_test_down:
                self.signals.plant_totem_signal.emit(0.0, False)
            was_test_down = test_state

            # Alt+O 桌面测试启动奥黛塔舞伴 (核辐射蓝扇)
            od_test_state = bool(
                (user32.GetAsyncKeyState(0x12) & 0x8000)
                and (user32.GetAsyncKeyState(0x4F) & 0x8000)
            )
            if od_test_state and not was_od_test_down:
                self.signals.odette_e1_signal.emit(0.0)
            was_od_test_down = od_test_state

            # Alt+V 桌面测试触发 10s 风套倒计时
            vv_test_state = bool(
                (user32.GetAsyncKeyState(0x12) & 0x8000)
                and (user32.GetAsyncKeyState(0x56) & 0x8000)
            )
            if vv_test_state and not was_vv_test_down:
                self.signals.vv_trigger_signal.emit(0.0)
            was_vv_test_down = vv_test_state

            # Alt+M 一键切换 极简省眼双灯 <-> 核辐射三叶完整版
            mode_state = bool(
                (user32.GetAsyncKeyState(0x12) & 0x8000)
                and (user32.GetAsyncKeyState(0x4D) & 0x8000)
            )
            if mode_state and not was_mode_down:
                self.signals.toggle_mode_signal.emit()
            was_mode_down = mode_state

    # ---------------- 鼠标拖拽与右键紫色菜单 ----------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_position = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton:
            self.move(event.globalPos() - self.drag_position)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.save_settings()
            event.accept()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #140c24;
                color: #e9d5ff;
                border: 1px solid #8b5cf6;
                font-family: 'Microsoft YaHei';
                font-size: 12px;
                padding: 4px;
            }
            QMenu::item {
                padding: 5px 16px;
            }
            QMenu::item:selected {
                background-color: #4c1d95;
                color: #ffffff;
            }
            QMenu::separator {
                height: 1px;
                background: #3b1f6e;
                margin: 3px 6px;
            }
        """)

        view_str = (
            self._tr("显示模式: 极简省眼双灯 (点击切至核辐射三叶 / Alt+M)", "View: Minimal Dual-Lamp (Click for Full / Alt+M)")
            if self.minimal_mode
            else self._tr("显示模式: 核辐射三叶完整版 (点击切至极简双灯 / Alt+M)", "View: Full Trefoil HUD (Click for Minimal / Alt+M)")
        )
        act_view = menu.addAction(view_str)
        act_beep = menu.addAction(
            self._tr("紫灯亮起轻提示音: 已开启 (点击关闭)", "Yae Safe-Overwrite Cue: ON (Click to disable)")
            if self.beep_on_yae_safe
            else self._tr("紫灯亮起轻提示音: 已关闭 (点击开启)", "Yae Safe-Overwrite Cue: OFF (Click to enable)")
        )
        act_od_beep = menu.addAction(
            self._tr("奥黛塔挂冰攻击提示音: 已开启 (点击关闭)", "Odette Cryo-Hit Cue: ON (Click to disable)")
            if self.beep_on_odette_hit
            else self._tr("奥黛塔挂冰攻击提示音: 已关闭 (点击开启)", "Odette Cryo-Hit Cue: OFF (Click to enable)")
        )
        act_center = menu.addAction(self._tr("回到角色头顶上方 (防卡鼠标位)", "Recenter Above Character"))
        menu.addSeparator()

        act_test = menu.addAction(self._tr("测试放置一株杀生樱 (Alt+T)", "Test Plant Totem (Alt+T)"))
        act_vv_test = menu.addAction(self._tr("测试风套 10s 倒计时 (Alt+V)", "Test VV 10s Shred (Alt+V)"))
        act_od_test = menu.addAction(self._tr("测试启动奥黛塔舞伴 (Alt+O)", "Test Odette Partner (Alt+O)"))
        act_reset = menu.addAction(self._tr("重置全部杀生樱与舞伴/风套 (F9 / Alt+R)", "Reset All Timers (F9 / Alt+R)"))
        menu.addSeparator()

        dur_str = (
            self._tr(f"版本模式: 7.x 强化 {YAE_CFG.enhanced_life_time_s:.1f}s + Q不删柱 (切至基础)", f"Kit Mode: 7.x Enhanced {YAE_CFG.enhanced_life_time_s:.1f}s + Q keeps totems")
            if self.engine.enhanced_7x_enabled
            else self._tr(f"版本模式: 基础 {YAE_CFG.base_life_time_s:.1f}s + Q删柱 (切至7.x强化)", f"Kit Mode: Base {YAE_CFG.base_life_time_s:.1f}s + Q clears totems")
        )
        act_dur = menu.addAction(dur_str)

        mode_str = (
            self._tr(f"神子按键模式: 锁定 {self.yae_slot} 号位 (点击切至全局自由按E)", f"Yae Key Mode: Locked to Slot {self.yae_slot} (Click for Global E)")
            if self.slot_lock
            else self._tr("神子按键模式: 全局自由按E (点击切至槽位锁定)", "Yae Key Mode: Global E (Click for Slot Lock)")
        )
        act_mode = menu.addAction(mode_str)

        slot_menu = menu.addMenu(self._tr("神子队伍栏位设置", "Yae Party Slot"))
        for s in (1, 2, 3, 4):
            act_s = slot_menu.addAction(self._tr(f"锁定在 {s} 号位 (按 {s} 键切人)", f"Lock to Slot {s} (Key {s})"))
            act_s.triggered.connect(lambda checked=False, num=s: self.set_slot(num))

        od_str = (
            self._tr("奥黛塔挂冰联动(核辐射蓝扇): 已开启 (自动识别E1蓝标)", "Odette Cryo Link (Blue Sectors): ON (Auto E1)")
            if self.odette_enabled
            else self._tr("奥黛塔挂冰联动(核辐射蓝扇): 已关闭 (点击开启)", "Odette Cryo Link (Blue Sectors): OFF (Click to enable)")
        )
        act_od = menu.addAction(od_str)

        od_slot_menu = menu.addMenu(
            self._tr(
                f"奥黛塔 Q 续杯栏位 ({'未绑/仅自动E1' if self.odette_slot == 0 else f'{self.odette_slot}号位'})",
                f"Odette Q Refresh Slot ({'Auto E1 only' if self.odette_slot == 0 else f'Slot {self.odette_slot}'})",
            )
        )
        act_od_s0 = od_slot_menu.addAction(self._tr("不绑定栏位 (仅全自动蓝标识别 E1)", "Unbound (Auto E1 Blue Icon only)"))
        act_od_s0.triggered.connect(lambda checked=False: self.set_odette_slot(0))
        for s in (1, 2, 3, 4):
            act_os = od_slot_menu.addAction(self._tr(f"绑定在 {s} 号位 (按 {s} 切人后按 Q 续满 21s)", f"Bind Slot {s} (Q refreshes 21s)"))
            act_os.triggered.connect(lambda checked=False, num=s: self.set_odette_slot(num))

        vv_slot_menu = menu.addMenu(
            self._tr(
                f"风套(砂糖)栏位 ({'已关闭' if self.anemo_slot == 0 else f'{self.anemo_slot}号位'})",
                f"Anemo / VV 4pc Slot ({'OFF' if self.anemo_slot == 0 else f'Slot {self.anemo_slot}'})",
            )
        )
        act_vv_s0 = vv_slot_menu.addAction(self._tr("关闭风套 10s 计时", "Disable VV 10s Timer"))
        act_vv_s0.triggered.connect(lambda checked=False: self.set_anemo_slot(0))
        for s in (1, 2, 3, 4):
            act_vs = vv_slot_menu.addAction(self._tr(f"绑定在 {s} 号位 (按 {s} 切人后按 E/Q 启动 10s)", f"Bind Slot {s} (E/Q starts 10s VV)"))
            act_vs.triggered.connect(lambda checked=False, num=s: self.set_anemo_slot(num))

        ver_str = (
            self._tr("充能格与蓝标像素核验: 已开启 (点击关闭)", "Pixel Verifier (Charges & Blue E2): ON")
            if self.verifier.enabled
            else self._tr("充能格与蓝标像素核验: 已关闭 (点击开启或按 F10 校准)", "Pixel Verifier: OFF (Click to enable / F10)")
        )
        act_ver = menu.addAction(ver_str)

        if self.fps_source == "rtss":
            fps_menu_title = self._tr(f"帧率模式: RTSS 实时追踪 (当前≈{int(round(self.current_fps))})", f"FPS Source: RTSS Live (~{int(round(self.current_fps))})")
        else:
            lock_tag = self._tr("内部锁-0.1ms", "Internal -0.1ms") if self.fixed_lock_type == "internal" else self._tr("外部锁无偏移", "External Cap")
            fps_menu_title = self._tr(f"帧率模式: 固定 {self.fixed_fps:g} ({lock_tag})", f"FPS Source: Fixed {self.fixed_fps:g} ({lock_tag})")
        fps_menu = menu.addMenu(fps_menu_title)

        act_src_rtss = fps_menu.addAction(
            f"{'✓ ' if self.fps_source == 'rtss' else '   '}" + self._tr("1. 直读 RTSS 实时帧率 (自动追踪真机)", "1. RTSS Live Frame Stream (Auto)")
        )
        act_src_rtss.triggered.connect(lambda checked=False: self.set_fps_source("rtss"))

        act_src_fixed_ext = fps_menu.addAction(
            f"{'✓ ' if (self.fps_source == 'fixed' and self.fixed_lock_type == 'external') else '   '}" + self._tr("2. 手动固定 - 外部锁 (RTSS/显卡驱动 无偏移)", "2. Fixed FPS - External Cap (RTSS/GPU, No Offset)")
        )
        act_src_fixed_ext.triggered.connect(lambda checked=False: self.set_fixed_lock_type("external"))

        act_src_fixed_int = fps_menu.addAction(
            f"{'✓ ' if (self.fps_source == 'fixed' and self.fixed_lock_type == 'internal') else '   '}" + self._tr("3. 手动固定 - 内部锁 (游戏内/解锁器 -0.1ms)", "3. Fixed FPS - Internal Cap (In-Game/Unlocker, -0.1ms)")
        )
        act_src_fixed_int.triggered.connect(lambda checked=False: self.set_fixed_lock_type("internal"))

        fps_menu.addSeparator()
        act_custom_fps = fps_menu.addAction(self._tr(f"自定义输入固定 FPS... (当前 {self.fixed_fps:g})", f"Custom Fixed FPS... (Current {self.fixed_fps:g})"))
        act_custom_fps.triggered.connect(lambda checked=False: QTimer.singleShot(0, self.prompt_custom_fixed_fps))

        preset_menu = fps_menu.addMenu(self._tr("选择常用固定挡位 FPS", "Preset Fixed FPS Targets"))
        for p_fps in (60, 90, 116, 120, 144, 165, 177, 178, 217, 240, 277, 384):
            peff, _, pk, _ = compute_locked_frame_physics(p_fps, self.fixed_lock_type)
            mark = "✓ " if (self.fps_source == "fixed" and abs(self.fixed_fps - p_fps) < 0.05) else "   "
            if self.fixed_lock_type == "internal":
                lbl = self._tr(f"{mark}{p_fps} 档 (内锁实效≈{peff:.1f}, k={pk}ms)", f"{mark}{p_fps} (Internal≈{peff:.1f}, k={pk}ms)")
            else:
                lbl = f"{mark}{p_fps} FPS (k={pk}ms)"
            act_p = preset_menu.addAction(lbl)
            act_p.triggered.connect(lambda checked=False, val=float(p_fps): self.set_fixed_fps_value(val))

        fps_menu.addSeparator()
        act_nortss = fps_menu.addAction(
            self._tr(
                f"RTSS未挂载回退帧率: {int(round(self.no_rtss_fps))} FPS (点击切至 {'120' if self.no_rtss_fps < 90 else '60'})",
                f"RTSS Fallback FPS: {int(round(self.no_rtss_fps))} (Click for {'120' if self.no_rtss_fps < 90 else '60'})",
            )
        )

        act_lang = menu.addAction(self._tr("语言 / Language: 中文 (点击切至 English)", "Language / 语言: English (Click for 中文)"))
        menu.addSeparator()
        act_quit = menu.addAction(self._tr("退出计时器", "Exit Timer"))

        chosen = menu.exec_(self.mapToGlobal(event.pos()))
        if chosen == act_view:
            self.on_toggle_minimal_mode()
        elif chosen == act_beep:
            self.beep_on_yae_safe = not self.beep_on_yae_safe
            self.save_settings()
            self.show_notice(
                self._tr("已开启紫灯亮起轻提示音", "Yae safe-overwrite cue ON") if self.beep_on_yae_safe else self._tr("已关闭轻提示音", "Yae cue OFF"),
                1.6,
            )
        elif chosen == act_od_beep:
            self.beep_on_odette_hit = not self.beep_on_odette_hit
            self.save_settings()
            self.show_notice(
                self._tr("已开启奥黛塔挂冰提示音", "Odette cryo cue ON") if self.beep_on_odette_hit else self._tr("已关闭奥黛塔挂冰提示音", "Odette cryo cue OFF"),
                1.6,
            )
        elif chosen == act_center:
            self.center_on_screen()
            self.show_notice(self._tr("已回到角色头顶上方", "Recentered above character"), 1.4)
        elif chosen == act_test:
            self.on_plant_totem(0.0, False)
        elif chosen == act_vv_test:
            self.on_vv_trigger(0.0)
        elif chosen == act_od_test:
            self.on_odette_e1(0.0)
        elif chosen == act_reset:
            self.on_clear_all()
        elif chosen == act_dur:
            self.engine.enhanced_7x_enabled = not self.engine.enhanced_7x_enabled
            self.q_destroys_totems = not self.engine.enhanced_7x_enabled
            self.save_settings()
            self.show_notice(
                self._tr("已切为 7.x 强化 (24.5s / Q不删柱)", "Switched to 7.x Enhanced (24.5s / Q keeps totems)")
                if self.engine.enhanced_7x_enabled
                else self._tr("已切为基础模式 (14.5s / Q删柱)", "Switched to Base Kit (14.5s / Q clears)"),
                2.0,
            )
        elif chosen == act_mode:
            self.slot_lock = not self.slot_lock
            self.save_settings()
            self.show_notice(
                self._tr(f"已锁定 {self.yae_slot} 号位按E", f"Locked Yae E to Slot {self.yae_slot}") if self.slot_lock else self._tr("已切为全局自由按E", "Switched to Global E"),
                1.8,
            )
        elif chosen == act_od:
            self.odette_enabled = not self.odette_enabled
            if not self.odette_enabled:
                self.odette.deactivate()
            self.odette_trigger.reset()
            self.save_settings()
            self.show_notice(
                self._tr("已开启奥黛塔核辐射蓝扇联动", "Odette Cryo Link ON") if self.odette_enabled else self._tr("已关闭奥黛塔核辐射蓝扇", "Odette Cryo Link OFF"),
                2.0,
            )
        elif chosen == act_ver:
            if self.verifier.enabled:
                self.verifier.enabled = False
                self.charge_trigger.reset()
                self.odette_trigger.reset()
                self.save_settings()
                self.show_notice(self._tr("已关闭像素核验 (神子切为 0.42s 防抖)", "Pixel verifier OFF (0.42s debounce)"), 2.0)
            elif len(self.verifier.coords) == 3:
                self.verifier.enabled = True
                self.charge_trigger.reset()
                self.odette_trigger.reset()
                self.save_settings()
                self.show_notice(self._tr("已开启青菱形+蓝标视觉核验", "Pixel verifier ON"), 2.0)
            else:
                self.calibrating_pts.clear()
                self.show_notice(self._tr("请把鼠标移至第 1 颗青菱形按 F10", "Hover diamond #1 and press F10"), 3.2)
        elif chosen == act_nortss:
            self.no_rtss_fps = 120.0 if self.no_rtss_fps < 90.0 else 60.0
            self.rtss.display_fps = self.no_rtss_fps
            self.save_settings()
            self.show_notice(self._tr(f"无RTSS默认帧率已设并记忆为 {int(round(self.no_rtss_fps))} FPS", f"RTSS fallback FPS set to {int(round(self.no_rtss_fps))}"), 2.0)
        elif chosen == act_lang:
            self.on_toggle_lang()
        elif chosen == act_quit:
            self.save_settings()
            self.running = False
            self.render_timer.stop()
            self.close()
            QApplication.quit()

    def set_slot(self, num: int):
        self.yae_slot = num
        self.slot_lock = True
        self.save_settings()
        self.show_notice(self._tr(f"已锁定神子在 {num} 号位", f"Yae locked to Slot {num}"), 1.8)

    def set_odette_slot(self, num: int):
        self.odette_slot = num
        self.save_settings()
        if num == 0:
            self.show_notice(self._tr("奥黛塔已切为仅自动识别 E1", "Odette set to Auto E1 only"), 1.8)
        else:
            self.show_notice(self._tr(f"奥黛塔 Q 续杯已绑定 {num} 号位", f"Odette Q refresh bound to Slot {num}"), 1.8)

    def set_anemo_slot(self, num: int):
        self.anemo_slot = num
        if num == 0:
            self.vv_timer.reset()
            self.show_notice(self._tr("已关闭风套 10s 计时", "VV 10s timer OFF"), 1.8)
        else:
            self.show_notice(self._tr(f"风套(砂糖)已绑定 {num} 号位", f"VV bound to Slot {num}"), 1.8)
        self.save_settings()

    def set_fps_source(self, src: str):
        self.fps_source = "fixed" if src == "fixed" else "rtss"
        self.fallback_accum_s = 0.0
        if self.fps_source == "fixed":
            self.rtss.close()
            self._refresh_fixed_fps_cache()
            self.current_fps = self._fixed_eff_fps
            self.eff_ratio = self._fixed_eff_ratio
            self.show_notice(self._fixed_status_notice(), 2.4)
        else:
            self.last_rtss_frame_perf = time.perf_counter()
            self.show_notice(self._tr("已切为直读 RTSS 实时帧率", "Switched to RTSS Live FPS"), 1.8)
        self.save_settings()
        self._force_render = True

    def set_fixed_lock_type(self, lock_kind: str):
        self.fixed_lock_type = "internal" if lock_kind == "internal" else "external"
        self.fps_source = "fixed"
        self.fallback_accum_s = 0.0
        self.rtss.close()
        self._refresh_fixed_fps_cache()
        self.current_fps = self._fixed_eff_fps
        self.eff_ratio = self._fixed_eff_ratio
        self.save_settings()
        self.show_notice(self._fixed_status_notice(), 2.4)
        self._force_render = True

    def set_fixed_fps_value(self, val: float):
        self.fixed_fps = max(20.0, min(1666.0, float(val)))
        self.fps_source = "fixed"
        self.fallback_accum_s = 0.0
        self.rtss.close()
        self._refresh_fixed_fps_cache()
        self.current_fps = self._fixed_eff_fps
        self.eff_ratio = self._fixed_eff_ratio
        self.save_settings()
        self.show_notice(self._fixed_status_notice(), 2.4)
        self._force_render = True

    def prompt_custom_fixed_fps(self):
        dlg = QInputDialog(self)
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowStaysOnTopHint)
        dlg.setWindowTitle(self._tr("自定义固定锁帧 FPS", "Custom Fixed FPS Cap"))
        mode_desc = (
            self._tr("内部锁 (-0.1ms 偏移: 游戏内设置 / 解锁器)", "Internal Cap (-0.1ms: In-Game / Unlocker)")
            if self.fixed_lock_type == "internal"
            else self._tr("外部锁 (无偏移: RTSS / 显卡驱动面板)", "External Cap (No Offset: RTSS / GPU Driver)")
        )
        dlg.setLabelText(
            self._tr(
                f"当前锁帧类型: {mode_desc}\n请输入你设定的锁帧 FPS (支持小数, 范围 20 ~ 1666):",
                f"Lock Type: {mode_desc}\nEnter target FPS (decimals supported, 20 ~ 1666):",
            )
        )
        dlg.setInputMode(QInputDialog.DoubleInput)
        dlg.setDoubleRange(20.0, 1666.0)
        dlg.setDoubleDecimals(2)
        dlg.setDoubleValue(self.fixed_fps)
        dlg.setStyleSheet("""
            QDialog {
                background-color: #140c24;
                color: #e9d5ff;
                font-family: 'Microsoft YaHei';
            }
            QLabel { color: #e9d5ff; font-size: 12px; }
            QDoubleSpinBox {
                background-color: #1e1338;
                color: #ffffff;
                border: 1px solid #8b5cf6;
                padding: 4px 6px;
                font-size: 13px;
            }
            QPushButton {
                background-color: #4c1d95;
                color: #ffffff;
                border: 1px solid #8b5cf6;
                padding: 5px 14px;
            }
            QPushButton:hover { background-color: #6d28d9; }
        """)
        if dlg.exec_() == QInputDialog.Accepted:
            self.set_fixed_fps_value(dlg.doubleValue())

    def closeEvent(self, event):
        self.save_settings()
        self.running = False
        try:
            self.render_timer.stop()
        except Exception:
            pass
        self.rtss.close()
        self.verifier._release_gdi()
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass
        super().closeEvent(event)
        QApplication.quit()

    # ---------------- 紫A (三叶匀速+0.25s安全顶柱线) × 蓝A (核辐射三扇顺时针扫空) 矢量绘制 ----------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode_Clear)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        self.render_to_painter(painter)

    def render_to_painter(self, painter: QPainter):
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        scale = self.ui_size / float(self.base_ui_size)
        painter.save()
        if abs(scale - 1.0) > 1e-4:
            painter.scale(scale, scale)

        if self.minimal_mode:
            self._render_minimal_hud(painter)
        else:
            self._render_trefoil_hud(painter)

        # 底部纯紫状态短提示胶囊 (双模式共享)
        if self.notice_timer > 0.0 and self.notice_text:
            alpha = min(230, int((self.notice_timer / 0.4) * 230)) if self.notice_timer < 0.4 else 230
            pill_bg = QColor(self.COL_PILL_BG.red(), self.COL_PILL_BG.green(), self.COL_PILL_BG.blue(), alpha)
            pill_bd = QColor(self.COL_BORDER.red(), self.COL_BORDER.green(), self.COL_BORDER.blue(), alpha)
            pill_fg = QColor(self.COL_TEXT_MAIN.red(), self.COL_TEXT_MAIN.green(), self.COL_TEXT_MAIN.blue(), alpha)

            pill_rect = QRectF(14.0, self.base_ui_size - 24.0, self.base_ui_size - 28.0, 20.0)
            painter.setPen(QPen(pill_bd, 1.0))
            painter.setBrush(QBrush(pill_bg))
            painter.drawRoundedRect(pill_rect, 10.0, 10.0)

            painter.setFont(self._font_pill)
            painter.setPen(QPen(pill_fg))
            painter.drawText(pill_rect, Qt.AlignCenter, self.notice_text)
        painter.restore()

    def _play_soft_cue(self):
        try:
            import winsound
            if self._yae_chime_path:
                winsound.PlaySound(self._yae_chime_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception:
            pass

    def _play_odette_cue(self):
        """奥黛塔挂冰攻击落地时通过系统主音频通道异步播放清脆 WAV 提示音"""
        try:
            import winsound
            if self._odette_chime_path:
                winsound.PlaySound(self._odette_chime_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception:
            pass

    def _render_minimal_hud(self, painter: QPainter):
        """
        极简零文字纯双灯模式 (无文字/无读数，余光一瞥即知):
          - 左紫灯: 12点钟最老柱提前 0.55s 亮灯 (吸收反应+0.12s前摇+0.25s KillSelf) -> 亮=可按E顶, 暗=别顶
          - 中央微胶囊: 纯整数实时 FPS
          - 右冰灯: 基于实测切砂糖+E耗时 0.75s -> 亮=可以切砂糖扩雷, 暗=别切(即将挂冰)
        """
        xc = self.base_ui_size / 2.0
        yc = self.base_ui_size / 2.0
        cutoff_s = self.odette.cfg.sucrose_swirl_cutoff_s

        # 1. 计算八重 12 点最老柱是否进入提前反应顶柱窗 (<= 0.55s 或已打完最后一击)
        q = self.engine.active_queue
        oldest = self.engine.totems[q[0]] if (len(q) > 0 and self.engine.totems[q[0]].active) else None
        yae_has = oldest is not None
        yae_rem = oldest.get_remaining_real_time(self.eff_ratio) if yae_has else 999.0
        yae_will_fire = oldest.will_fire_again(self.eff_ratio) if yae_has else False
        yae_can_overwrite = yae_has and ((not yae_will_fire) or (yae_rem <= self.yae_pre_cue_s))

        if yae_can_overwrite and (not self._last_yae_safe_state) and self.beep_on_yae_safe:
            self._play_soft_cue()
        self._last_yae_safe_state = yae_can_overwrite

        # 2. 计算奥黛塔挂冰 vs 切砂糖 E (实测 0.75s): 亮=可扩, 暗=不能扩/关闭
        od_act = self.odette_enabled and self.odette.active and self.odette.will_attack_again()
        od_rem = self.odette.get_remaining_cryo_s() if od_act else 999.0
        can_swirl_lit = self.odette_enabled and ((not od_act) or (od_rem > cutoff_s))

        lamp_w = 54.0
        lamp_h = 28.0
        mid_w = 40.0
        gap = 8.0
        total_w = lamp_w * 2.0 + mid_w + gap * 2.0
        x0 = xc - total_w / 2.0
        y0 = yc - lamp_h / 2.0

        # ----- 左紫灯: 亮=可按E顶柱, 暗=等待 -----
        r_left = QRectF(x0, y0, lamp_w, lamp_h)
        if yae_can_overwrite:
            painter.setPen(QPen(QColor(233, 213, 255, 255), 2.2))
            painter.setBrush(QBrush(QColor(192, 132, 252, 240)))
        else:
            painter.setPen(QPen(QColor(91, 56, 150, 95), 1.2))
            painter.setBrush(QBrush(QColor(20, 12, 36, 105)))
        painter.drawRoundedRect(r_left, 14.0, 14.0)

        # ----- 中央微胶囊: 纯整数 FPS -----
        r_mid = QRectF(x0 + lamp_w + gap, y0 + 2.0, mid_w, lamp_h - 4.0)
        painter.setPen(QPen(self.COL_BORDER, 1.3))
        painter.setBrush(QBrush(self.COL_CORE_BG))
        painter.drawRoundedRect(r_mid, 8.0, 8.0)

        fps_int = max(1, min(2500, int(round(self.current_fps))))
        painter.setFont(self._font_fps_min)
        painter.setPen(QPen(self.COL_TEXT_MAIN))
        painter.drawText(r_mid, Qt.AlignCenter, f"{fps_int}")

        # ----- 右冰灯: 亮=可以扩雷, 暗=别切/即将挂冰 -----
        r_right = QRectF(x0 + lamp_w + mid_w + gap * 2.0, y0, lamp_w, lamp_h)
        if can_swirl_lit:
            painter.setPen(QPen(QColor(186, 230, 253, 255), 2.2))
            painter.setBrush(QBrush(QColor(56, 189, 248, 235)))
        else:
            painter.setPen(QPen(QColor(56, 189, 248, 65), 1.2))
            painter.setBrush(QBrush(QColor(14, 30, 52, 95)))
        painter.drawRoundedRect(r_right, 14.0, 14.0)

    def _render_trefoil_hud(self, painter: QPainter):
        xc = self.base_ui_size / 2.0
        yc = self.base_ui_size / 2.0
        r_core = 30.0
        r_start = 36.0
        r_end = 96.0
        r_tip = 114.0
        w_half = 14.0

        # ===== Layer 1: 核辐射三扇 (每扇占 1/3 总时长, 扇内先快后慢平滑减速吸收空隙时间; 删去"可扩"二字) =====
        #   - 风套阶段 (> 3.33s, 右/下两格): 纯翠绿显示风套剩余秒数
        #   - 走入左上角扇区 (<= 3.33s) 或风套结束: 切回冰蓝色显示奥黛塔 2.0s 挂冰间隔 (全程常亮不暗)
        if self.odette_enabled or (self.anemo_slot > 0):
            r_blue_in = 36.0
            r_blue_out = 68.0
            span_deg = 62.0
            valley_starts_qt = (61.0, -59.0, 181.0)  # 右(61->-1), 下(-59->-121), 左上(181->119)

            od_act = self.odette_enabled and self.odette.active and self.odette.will_attack_again()
            od_rem_s = self.odette.get_remaining_cryo_s() if od_act else 999.0

            vv_act = self.vv_timer.active
            vv_frac = self.vv_timer.get_ratio()
            show_vv_phase = vv_act and (vv_frac > (1.0 / 3.0))  # 右/下两格 (>3.33s) 显示绿色风套

            if show_vv_phase:
                disp_frac = vv_frac
                center_txt = f"{self.vv_timer.rem_s:.1f}"
                sec_track_bg = QColor(10, 38, 24, 175)
                sec_fill_col = QColor(34, 197, 94, 220)      # 纯正翠绿 (#22c55e)
                sec_bd_col = QColor(134, 239, 172, 225)      # #86efac
                sec_txt_col = QColor(220, 252, 231, 250)
            elif od_act:
                disp_frac = self.odette.get_remaining_ratio()
                center_txt = f"{od_rem_s:.1f}"
                sec_track_bg = self.COL_ICE_TRACK_BG
                sec_fill_col = self.COL_ICE_FILL
                sec_bd_col = self.COL_ICE_BORDER
                sec_txt_col = self.COL_ICE_TEXT
            else:
                disp_frac = 1.0
                center_txt = ""
                sec_track_bg = self.COL_ICE_TRACK_BG
                sec_fill_col = self.COL_ICE_FILL
                sec_bd_col = self.COL_ICE_BORDER
                sec_txt_col = self.COL_ICE_TEXT

            for s_idx, start_deg in enumerate(valley_starts_qt):
                end_deg = start_deg - span_deg
                track_path = self._valley_track_paths[s_idx]

                painter.setPen(QPen(sec_bd_col, 1.3))
                painter.setBrush(QBrush(sec_track_bg))
                painter.drawPath(track_path)

                lo = (2 - s_idx) / 3.0
                hi = (3 - s_idx) / 3.0
                u = max(0.0, min(1.0, (disp_frac - lo) / (hi - lo)))
                # 扇内先快后慢 (u^1.75): 刚进扇区按较快角速度推进, 越靠近结束边界越缓慢变慢
                seg_fill = u ** 1.75
                if seg_fill > 0.005:
                    fill_sweep = -span_deg * seg_fill
                    fill_start = end_deg - fill_sweep
                    fill_path = _make_annular_sector(xc, yc, r_blue_in, r_blue_out, fill_start, fill_sweep)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(sec_fill_col))
                    painter.drawPath(fill_path)
                    painter.setPen(QPen(sec_bd_col, 1.3))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(track_path)

            if center_txt:
                painter.setFont(self._font_ice)
                painter.setPen(QPen(sec_txt_col))
                painter.drawText(QRectF(xc - 24.0, yc + 43.0, 48.0, 18.0), Qt.AlignCenter, center_txt)

        # ===== Layer 2 (雷风扇): 八重 3 株杀生樱 =====
        # 判断 1 (本轮能否 3E): 只要 12 点钟最老柱从本轮蓄能 0 秒起就算出结束时能稳按出 3 个 E, 整个雷风扇外框亮起电紫
        # 判断 2 (单柱临近落雷): 剩余 <=0.12s 时柱条内部由暗紫转亮粉紫提示落雷/单顶
        angles = (-math.pi / 2.0, math.pi / 6.0, 5.0 * math.pi / 6.0)
        pos_to_idx = self.engine.display_slots
        icd_map = self.engine.predict_next_hits_icd(self.eff_ratio)

        oldest_idx = pos_to_idx[0]
        oldest_tot = self.engine.totems[oldest_idx] if oldest_idx is not None else None
        if oldest_tot is not None and oldest_tot.active:
            rem_12_cycle = oldest_tot.get_remaining_real_time(self.eff_ratio)
            can_3e_cycle = self.yae_charges.can_finish_3e_by(rem_12_cycle)
        else:
            can_3e_cycle = (self.yae_charges.ready_charges >= 3) or self.yae_charges.can_finish_3e_by(0.0)

        for pos in range(3):
            theta = angles[pos]
            t_idx = pos_to_idx[pos]
            totem = self.engine.totems[t_idx] if t_idx is not None else None
            is_act = bool(totem is not None and totem.active)

            ux, uy = math.cos(theta), math.sin(theta)
            vx, vy = -math.sin(theta), math.cos(theta)

            p1x, p1y = xc + r_start * ux, yc + r_start * uy
            p2x, p2y = xc + r_end * ux, yc + r_end * uy

            c1 = QPoint(int(round(p1x - w_half * vx)), int(round(p1y - w_half * vy)))
            c2 = QPoint(int(round(p1x + w_half * vx)), int(round(p1y + w_half * vy)))
            c3 = QPoint(int(round(p2x + w_half * vx)), int(round(p2y + w_half * vy)))
            c4 = QPoint(int(round(p2x - w_half * vx)), int(round(p2y - w_half * vy)))
            poly_slot = QPolygonF([c1, c2, c3, c4])

            # 雷风扇整体明暗开关: 本轮能稳放 3E -> 整体亮起; 不能 3E -> 整体半透明暗下去
            slot_bg_col = (
                (self.COL_SLOT_ACT_BG if is_act else self.COL_SLOT_EMPTY_BG)
                if can_3e_cycle
                else (QColor(20, 12, 36, 72) if is_act else QColor(20, 12, 36, 48))
            )
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(slot_bg_col))
            painter.drawPolygon(poly_slot)

            if is_act:
                prog = totem.get_progress(self.eff_ratio)
                rem_s = totem.get_remaining_real_time(self.eff_ratio)
                will_fire = totem.will_fire_again(self.eff_ratio)
                in_safe_overwrite = (not will_fire) or (rem_s <= self.trefoil_pink_cue_s)

                if pos == 0:
                    if in_safe_overwrite and (not self._last_yae_safe_state) and self.beep_on_yae_safe:
                        self._play_soft_cue()
                    self._last_yae_safe_state = in_safe_overwrite

                pfx = p1x + prog * (p2x - p1x)
                pfy = p1y + prog * (p2y - p1y)
                f3 = QPoint(int(round(pfx + w_half * vx)), int(round(pfy + w_half * vy)))
                f4 = QPoint(int(round(pfx - w_half * vx)), int(round(pfy - w_half * vy)))

                painter.setPen(Qt.NoPen)
                # 不再在最后一瞬间突兀变粉: 统一纯紫填充，整体明暗由 can_3e_cycle 控制
                fill_col = QColor(168, 85, 247, 235) if can_3e_cycle else QColor(139, 92, 246, 85)
                painter.setBrush(QBrush(fill_col))
                painter.drawPolygon(QPolygonF([c1, c2, f3, f4]))

                tx = xc + ((r_start + r_end) / 2.0) * ux
                ty = yc + ((r_start + r_end) / 2.0) * uy
                painter.setFont(self._font_sub)
                txt_col = self.COL_TEXT_SUB if can_3e_cycle else QColor(216, 180, 254, 110)
                painter.setPen(QPen(txt_col))
                painter.drawText(QRectF(tx - 24.0, ty - 10.0, 48.0, 20.0), Qt.AlignCenter, f"{rem_s:.1f}")

            # 外框描边: 本轮能稳放 3E 时全体外框亮起 (#d8b4fe), 不能 3E 时整体降透明暗下去
            if can_3e_cycle:
                bd_col = self.COL_BORDER_SAFE if is_act else QColor(168, 85, 247, 195)
                bd_w = 2.2 if (is_act and pos == 0) else 1.9
            else:
                bd_col = QColor(139, 92, 246, 75) if is_act else QColor(76, 45, 130, 50)
                bd_w = 1.4
            painter.setPen(QPen(bd_col, bd_w))
            painter.setBrush(Qt.NoBrush)
            painter.drawPolygon(poly_slot)

            tip_pt = QPoint(int(round(xc + r_tip * ux)), int(round(yc + r_tip * uy)))
            painter.setPen(Qt.NoPen)
            if is_act:
                if icd_map.get(t_idx, False):
                    tip_col = self.COL_TIP_ATTACH if can_3e_cycle else QColor(216, 180, 254, 95)
                    painter.setBrush(QBrush(tip_col))
                    painter.drawEllipse(tip_pt, 4, 4)
                else:
                    tip_col = self.COL_TIP_NORMAL if can_3e_cycle else QColor(139, 92, 246, 85)
                    painter.setBrush(QBrush(tip_col))
                    painter.drawEllipse(tip_pt, 3, 3)
            else:
                tip_col = self.COL_TIP_EMPTY if can_3e_cycle else QColor(59, 38, 94, 55)
                painter.setBrush(QBrush(tip_col))
                painter.drawEllipse(tip_pt, 2, 2)

        if pos_to_idx[0] is None or not self.engine.totems[pos_to_idx[0]].active:
            self._last_yae_safe_state = False

        # ===== Layer 3: 中心深紫雷核 + 3E 就绪亮圈 + 按键瞬时 0.40s 白色节奏弧 + 居中 FPS =====
        core_bd_col = self.COL_BORDER_SAFE if can_3e_cycle else QColor(109, 40, 217, 150)
        core_bd_w = 2.6 if can_3e_cycle else 1.8
        painter.setPen(QPen(core_bd_col, core_bd_w))
        painter.setBrush(QBrush(self.COL_CORE_BG))
        painter.drawEllipse(QPoint(int(xc), int(yc)), int(r_core), int(r_core))

        # E 技能连放节奏辅助弧 (按下 E 键瞬间立刻按 0.40s 节拍顺时针收束)
        beat_prog = self.yae_charges.get_beat_progress()
        if beat_prog > 0.01:
            r_beat = r_core - 3.2
            beat_rect = QRectF(xc - r_beat, yc - r_beat, r_beat * 2.0, r_beat * 2.0)
            painter.setPen(QPen(QColor(255, 255, 255, 230), 2.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawArc(beat_rect, 90 * 16, -int(round(beat_prog * 360.0 * 16)))

        fps_int = max(1, min(2500, int(round(self.current_fps))))
        painter.setFont(self._font_fps_trefoil)
        painter.setPen(QPen(self.COL_TEXT_MAIN if can_3e_cycle else QColor(167, 139, 250, 210)))
        painter.drawText(
            QRectF(xc - r_core, yc - r_core, r_core * 2.0, r_core * 2.0),
            Qt.AlignCenter,
            f"{fps_int}",
        )


# ==================== 提权与单实例管理 ====================
def ensure_admin_for_genshin():
    if "--elevated-attempt" in sys.argv:
        return
    try:
        if shell32.IsUserAnAdmin():
            return
        if getattr(sys, "frozen", False):
            params = "--elevated-attempt"
        else:
            script_path = os.path.abspath(__file__)
            params = f'"{script_path}" --elevated-attempt'
        ret = shell32.ShellExecuteW(None, "runas", sys.executable, params, BASE_DIR, 1)
        if int(ret) > 32:
            sys.exit(0)
    except Exception:
        pass


def enforce_single_instance():
    try:
        import psutil
        my_pid = os.getpid()
        exe_name = os.path.basename(sys.executable).lower() if getattr(sys, "frozen", False) else ""
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            if proc.info["pid"] == my_pid:
                continue
            pname = (proc.info.get("name") or "").lower()
            cmd = " ".join(proc.info.get("cmdline") or [])
            if "--self-test" in cmd:
                continue
            is_old_py = ("python" in pname) and ("yae_fps_timer.py" in cmd)
            is_old_exe = bool(exe_name) and (pname == exe_name)
            if is_old_py or is_old_exe:
                try:
                    proc.kill()
                except Exception:
                    pass
    except Exception:
        pass


def run_headless_self_test() -> int:
    """无窗口离线自检 (不启动任何后台驻留 GUI)"""
    # 1. 验证 7.2.0 JSON 自动加载 (若存在本地拆包目录) 与内置常量一致性
    if os.path.exists(SPEC_720_DIR):
        assert YAE_CFG.loaded_from_json, "Failed to load 7.2.0 FoxTower JSON!"
    assert abs(YAE_CFG.base_life_time_s - 14.5) < 1e-6
    assert abs(YAE_CFG.enhanced_life_time_s - 24.5) < 1e-6
    assert abs(YAE_CFG.kill_self_s - 0.25) < 1e-6
    assert abs(YAE_CFG.dh_delay_s - 0.8) < 1e-6
    assert YAE_CFG.dh_think_interval_ms == 3000
    assert YAE_CFG.charge_fixed_steps == 51

    # 2. 验证顺时针队列 1 -> 2 -> 3 -> 顶替最老 + 2.500s 真实时间 ICD 在高帧率不抢跑
    eng = YaeCombatEngine(YAE_CFG)
    for exp_q in ([0], [0, 1], [0, 1, 2], [1, 2, 0]):
        eng.plant_totem(from_vanish=True)
        assert list(eng.active_queue) == exp_q
    eng_icd = YaeCombatEngine(YAE_CFG)
    eng_icd.icd_active = True
    eng_icd.icd_elapsed_s = 0.0
    eng_icd.icd_hit_count = 1
    for _ in range(650):  # 277 FPS (3.61ms*650 = 2.346s < 2.500s), 但 k_ms=4*650 = 2600ms
        eng_icd.step_frame(1.0 / 277.0, 4)
    assert eng_icd.icd_active, "2.5s ICD must NOT reset early at 2.35s real time!"
    for _ in range(45):  # 再走 ~0.16s -> 超过 2.500s 真实时间
        eng_icd.step_frame(1.0 / 277.0, 4)
    assert not eng_icd.icd_active

    # 3. 验证 60 / 63 / 119 / 387 FPS 7.2.0 双时钟精度、发数与单调性
    checks = [
        (60.0,  True,  9, 2.9500, 0.002),
        (63.0,  True,  9, 2.9841, 0.002),
        (119.0, True,  8, 3.1513, 0.005),
        (387.0, True,  10, 2.5840, 0.005),  # 理想零抖 387 FPS 达 10 击 (0.80+9*2.584=24.056s<24.5s)
        (375.0, True,  9, 2.6667, 0.005),   # 对应 387.mp4 实录含波动均帧 (~375 FPS) 9 击
        (60.0,  False, 5, 2.9500, 0.002),   # 基础 14.5s 模式精确 5 击
    ]
    for fps, enh, exp_hits, exp_int, tol in checks:
        s = SesshouSakura(0, YAE_CFG)
        s.activate(enhanced_7x=enh, from_vanish=True)
        ft_s = 1.0 / fps
        k_ms = frame_step_k_ms(1000.0 / fps)
        eff_r = get_timer_ratio(fps)
        t_cur = 0.0
        hits = []
        last_prog = 0.0
        while s.active and t_cur < 30.0:
            t_cur += ft_s
            evs = s.step_frame(ft_s, k_ms)
            p = s.get_progress(eff_r)
            if "HIT" in evs:
                hits.append(t_cur)
                last_prog = 0.0
            else:
                assert p + 1e-9 >= last_prog, f"Non-monotonic progress at {fps} FPS!"
                last_prog = p
        mean_i = sum(hits[i] - hits[i - 1] for i in range(1, len(hits))) / (len(hits) - 1)
        assert len(hits) == exp_hits, f"FPS {fps} enh={enh}: expected {exp_hits} hits, got {len(hits)}"
        assert abs(mean_i - exp_int) <= tol, f"FPS {fps}: mean {mean_i:.4f}s vs {exp_int:.4f}s"

    # 4. 验证自适应 RTSSPresentDenoiser (<=200fps用W=5, >200fps用W=8) 在全档位精度
    import random
    rng = random.Random(42)
    denoise_checks = [
        (60.0,  2.9499, 0.080),
        (116.0, 2.9011, 0.080),
        (119.0, 3.1345, 0.065),
        (177.0, 2.8400, 0.075),
        (280.0, 2.7248, 0.048),
        (387.0, 2.6372, 0.052),
    ]
    abs_errs_ms = []
    for fps, real_int, scpu in denoise_checks:
        nom = 1000.0 / fps
        dn = RTSSPresentDenoiser(window=8)
        s = SesshouSakura(0, YAE_CFG)
        s.activate(enhanced_7x=True, from_vanish=True)
        prev_eps = rng.gauss(0.0, 0.25)
        t_cur = 0.0
        hits = []
        while s.active and t_cur < 30.0:
            eps = rng.gauss(0.0, 0.25)
            fm = max(0.8, nom + rng.gauss(0.0, scpu) + (eps - prev_eps))
            prev_eps = eps
            t_cur += fm * 1e-3
            if "HIT" in s.step_frame(fm * 1e-3, dn.push_ms(fm)):
                hits.append(t_cur)
        mean_i = sum(hits[i] - hits[i - 1] for i in range(1, len(hits))) / (len(hits) - 1)
        abs_errs_ms.append(abs(mean_i - real_int) * 1000.0)
    denoise_mae_ms = sum(abs_errs_ms) / len(abs_errs_ms)
    assert denoise_mae_ms < 25.0, f"Denoiser MAE too high: {denoise_mae_ms:.1f}ms"

    # 5. 验证青菱形色度判别与 ChargeDropTrigger 防狂按 E / 防未放出 / 防切人误触状态机
    assert ChargeVisualVerifier._is_cyan_rgb(0, 200, 252)
    assert not ChargeVisualVerifier._is_cyan_rgb(149, 149, 146)
    assert not ChargeVisualVerifier._is_cyan_rgb(255, 255, 255)
    assert not ChargeVisualVerifier._is_cyan_rgb(110, 160, 120)
    assert not ChargeVisualVerifier._is_cyan_rgb(94, 158, 203)  # 过滤桌面浅蓝误判

    trig = ChargeDropTrigger()
    fired_times = []
    # 模拟 100Hz 连续采样 2.0s: 每 60ms 狂按一次 E (共 33 次)，真实只放出 3 株 (0.25s/0.67s/1.09s 菱形跌落)
    for step in range(200):
        t_sim = step * 0.010
        if step % 6 == 0:
            trig.note_e_press(t_sim)
        if t_sim < 0.25:
            raw_c = 2 if step == 10 else 3  # 注入 1 帧单点干扰，必须被 2 帧稳定性过滤
        elif t_sim < 0.67:
            raw_c = 2
        elif t_sim < 1.09:
            raw_c = 1
        else:
            raw_c = 0
        ok, comp_s, from_van = trig.update(raw_c, t_sim, slot_allowed=True)
        if ok:
            assert abs(comp_s - ChargeDropTrigger.COMPENSATE_FROM_VANISH_S) < 1e-6 and from_van
            fired_times.append(t_sim)
    assert len(fired_times) == 3, f"Spam-E test expected 3 triggers, got {len(fired_times)}: {fired_times}"

    # 模拟 1 格充能时按 E 失败后立刻切人离场 (1->0): 必须被 swap_guard 拦截
    trig2 = ChargeDropTrigger()
    trig2.update(1, 0.0)
    trig2.note_e_press(0.50)
    trig2.note_swap(0.55)
    assert not trig2.update(0, 0.56)[0]
    assert not trig2.update(0, 0.57)[0]

    # 模拟按 1 切上八重 (只剩 1 格充能) 后立刻按 E 放柱 (1->0): 必须正常放行
    trig3 = ChargeDropTrigger()
    trig3.update(0, 0.0)
    trig3.note_swap(0.40)
    trig3.update(1, 0.43)
    trig3.update(1, 0.44)
    trig3.note_e_press(0.46)
    assert not trig3.update(0, 0.71)[0]  # 第 1 帧待确认
    assert trig3.update(0, 0.72)[0]      # 第 2 帧确认，成功触发!

    # 验证 0.262s 菱形延迟回补后首击准确落在 1.750 - 0.262 = 1.488s
    s_comp = SesshouSakura(0, YAE_CFG)
    s_comp.activate(enhanced_7x=True, initial_elapsed_s=ChargeDropTrigger.COMPENSATE_FROM_VANISH_S, from_vanish=True)
    t_c = 0.0
    while t_c < 2.5:
        t_c += 1.0 / 120.0
        if "HIT" in s_comp.step_frame(1.0 / 120.0, frame_step_k_ms(1000.0 / 120.0)):
            break
    assert abs((t_c + ChargeDropTrigger.COMPENSATE_FROM_VANISH_S) - 1.750) <= 0.025, f"Comp hit1={t_c:.4f}s"

    # 6. 验证奥黛塔 7.2.0 60Hz FixedUpdate (全帧率零漂移 2.000s × 10 刀) 与 E1 蓝标自动识别
    if os.path.exists(SPEC_ODETTE_DIR):
        assert ODETTE_CFG.loaded_from_json, "Failed to load 7.2.0 Odette MoveAsist JSON!"
    assert abs(ODETTE_CFG.attack_interval_s - 2.0) < 1e-6 and ODETTE_CFG.attack_fixed_steps == 120
    for od_fps in (60.0, 116.0, 119.0, 280.0):
        od = OdettePartnerEngine(ODETTE_CFG)
        od.activate(initial_elapsed_s=ODETTE_CFG.e1_blue_comp_s)
        ft_s = 1.0 / od_fps
        t_o = 0.0
        o_hits = []
        while od.active and t_o < 25.0:
            t_o += ft_s
            if "CRYO_HIT" in od.step_frame(ft_s):
                o_hits.append(t_o + ODETTE_CFG.e1_blue_comp_s)
        assert len(o_hits) == 10, f"Odette {od_fps}fps expected 10 hits, got {len(o_hits)}"
        o_ints = [o_hits[i] - o_hits[i - 1] for i in range(1, len(o_hits))]
        o_mean = sum(o_ints) / len(o_ints)
        assert abs(o_mean - 2.000) <= 0.015, f"Odette {od_fps}fps mean interval={o_mean:.4f}s"
        assert abs(o_hits[0] - 2.500) <= 0.025, f"Odette {od_fps}fps hit1={o_hits[0]:.4f}s"

    # 验证 OdetteE1Trigger: E1变蓝触发 / E2变灰不触发 / 切回未过期E2不触发 / 八重3菱形不触发
    ot = OdetteE1Trigger()
    assert not ot.update(0, 0.0, 0.00)[0]
    ot.note_swap(0.10)
    ot.note_e_press(0.20)
    assert not ot.update(0, 1.0, 0.23)[0]  # 第 1 帧待确认
    ok_o1, comp_o1 = ot.update(0, 1.0, 0.24)
    assert ok_o1 and abs(comp_o1 - ODETTE_CFG.e1_blue_comp_s) < 1e-6
    # E2 按下导致蓝变灰 (下降沿): 不应触发
    ot.note_e_press(0.85)
    assert not ot.update(0, 0.0, 0.90)[0]
    assert not ot.update(0, 0.0, 0.91)[0]
    # 切回奥黛塔时原本蓝标还在 (未按E): 不应触发
    ot.note_swap(3.00)
    assert not ot.update(0, 1.0, 3.03)[0]
    assert not ot.update(0, 1.0, 3.04)[0]

    # 6.5 验证连按 E 视觉冻结不乱跳 (0.85s 停手后再轮转) + 风套 10s 计时与 2s 预提醒
    eng_f = YaeCombatEngine(YAE_CFG)
    for _ in range(3):
        eng_f.plant_totem(from_vanish=True)
        for _ in range(50):
            eng_f.step_frame(1.0 / 120.0, 8)
    for _ in range(120):
        eng_f.step_frame(1.0 / 120.0, 8)
    assert eng_f.display_slots == [0, 2, 1], f"Initial settled slots: {eng_f.display_slots}"
    # 顶掉第 1 株 (slot 0) 后 0.4s 内 (<0.85s), display_slots 必须保持 [0, 2, 1] 原地不动
    eng_f.plant_totem(from_vanish=True)
    for _ in range(48):
        eng_f.step_frame(1.0 / 120.0, 8)
    assert eng_f.display_slots == [0, 2, 1], f"Frozen during combo failed: {eng_f.display_slots}"
    # 停手继续走满 >0.85s 后, 统一结算轮转为 [1(最老), 0(最新), 2(次老)]
    for _ in range(70):
        eng_f.step_frame(1.0 / 120.0, 8)
    assert eng_f.display_slots == [1, 0, 2], f"Post-settle rotation failed: {eng_f.display_slots}"

    vv = VVShredTimer()
    assert not vv.active and vv.is_pre_warn()
    vv.trigger(windup_s=0.50)
    vv.step_frame(0.50)
    assert vv.active and abs(vv.rem_s - 10.0) < 1e-6 and not vv.is_pre_warn()
    vv.step_frame(8.20)
    assert abs(vv.rem_s - 1.8) < 1e-6 and vv.is_pre_warn()
    vv.step_frame(2.00)
    assert (not vv.active) and vv.is_pre_warn()

    # 6.6 验证砂糖安全扩雷窗口(1.05s) 与 八重本轮蓄能能否稳放 3E 推演
    assert abs(ODETTE_CFG.sucrose_swirl_cutoff_s - 1.05) < 1e-6
    yc_trk = YaeChargeTracker()
    assert yc_trk.can_finish_3e_by(2.84) and abs(yc_trk.get_cd_to_full_3()) < 1e-6
    yc_trk.start_beat()
    assert yc_trk.get_beat_progress() > 0.99
    yc_trk.consume_one()  # 剩2格, cd=[4.0] > 2.84 -> 本轮暗
    assert not yc_trk.can_finish_3e_by(2.84)
    yc_trk.step_frame(1.20)  # cd=[2.80] <= 2.84 -> 本轮结束时 3 格已 100% 全满, 稳亮!
    assert yc_trk.can_finish_3e_by(2.84)
    yc_trk.sync_observed(3)
    assert abs(yc_trk.get_cd_to_full_3()) < 1e-6

    # 7. 验证固定锁帧外部/内部(-0.1ms)公式、RTSS 读取器预热、去噪流速比与坐标文件加载
    eff_e, _, k_e, r_e = compute_locked_frame_physics(384.0, "external")
    assert abs(eff_e - 384.0) < 1e-6 and k_e == 3 and abs(r_e - (1000.0 / 384.0) / 3.0) < 1e-6
    eff_i, _, k_i, r_i = compute_locked_frame_physics(384.0, "internal")
    assert abs(eff_i - 399.3344) < 0.01 and k_i == 3 and abs(r_i - 2.504167 / 3.0) < 1e-4
    _, _, k_277, _ = compute_locked_frame_physics(277.0, "internal")
    assert k_277 == 4
    _, _, k_safe, _ = compute_locked_frame_physics(1667.0, "internal")
    assert k_safe == 1

    rtss = RTSSFrameStream()
    _, found, dfps = rtss.poll_new_frames()
    eff_r = rtss.get_effective_ratio()
    rtss.close()
    ver = ChargeVisualVerifier()
    assert ver.enabled and len(ver.coords) == 3
    print(
        f"[SELF-TEST PASS] Yae 7.2.0 ({YAE_CFG.base_life_time_s}s/{YAE_CFG.enhanced_life_time_s}s, DH=3000ms, Charge=51f) | "
        f"Odette 7.2.0 (2.0s FixedUpdate=120f, 10 hits, E1-Blue OK) | "
        f"Denoise(W=8) MAE={denoise_mae_ms:.1f}ms | SpamE(33->3) OK | "
        f"RTSS found={found} fps={int(round(dfps))} eff_R={eff_r:.4f} | Verifier={ver.enabled} Coords={ver.coords}"
    )
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(run_headless_self_test())

    ensure_admin_for_genshin()
    enforce_single_instance()
    app = QApplication(sys.argv)
    overlay = RadialFanOverlay()
    overlay.show()
    sys.exit(app.exec_())
