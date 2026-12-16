"""Ícone na bandeja do Windows + notificações, só com ctypes (sem dependências)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading

u32 = ctypes.windll.user32
s32 = ctypes.windll.shell32
k32 = ctypes.windll.kernel32

WM_USER = 0x0400
WM_BANDEJA = WM_USER + 20
WM_COMANDO = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_LBUTTONDBLCLK = 0x0203
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
NIN_BALLOONUSERCLICK = WM_USER + 5
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
NIIF_INFO = 1
TPM_RIGHTBUTTON = 0x0002
MF_STRING, MF_SEPARATOR = 0, 0x0800
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x10, 0x40

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.DefWindowProcW.restype = LRESULT
u32.CreateWindowExW.restype = wt.HWND
u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
u32.LoadImageW.restype = wt.HANDLE
u32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
u32.CreatePopupMenu.restype = wt.HMENU
u32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
u32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
u32.DestroyMenu.argtypes = [wt.HMENU]
u32.DestroyWindow.argtypes = [wt.HWND]
u32.SetForegroundWindow.argtypes = [wt.HWND]
k32.GetModuleHandleW.restype = wt.HMODULE


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]


s32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]

_ABRIR, _FILA, _SAIR = 1, 2, 3


class Bandeja:
    """menu() -> lista de (id, texto); ao_comando(id) é chamado na thread da bandeja."""

    def __init__(self, icone: str, dica: str, ao_abrir, ao_alternar_fila, ao_sair, fila_ativa):
        self.icone_arquivo = icone
        self.dica = dica
        self.ao_abrir = ao_abrir
        self.ao_alternar_fila = ao_alternar_fila
        self.ao_sair = ao_sair
        self.fila_ativa = fila_ativa
        self.hwnd = None
        self._pronto = threading.Event()
        self._proc = WNDPROC(self._wndproc)        # manter referência viva
        self._t = threading.Thread(target=self._rodar, name="bandeja", daemon=True)

    def iniciar(self):
        self._t.start()
        self._pronto.wait(5)

    def _dados(self) -> NOTIFYICONDATAW:
        d = NOTIFYICONDATAW()
        d.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        d.hWnd = self.hwnd
        d.uID = 1
        return d

    def _rodar(self):
        hinst = k32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "CapCutEncoderBandeja"
        u32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = u32.CreateWindowExW(0, wc.lpszClassName, "CapCut Encoder", 0, 0, 0, 0, 0,
                                        None, None, hinst, None)
        hicon = u32.LoadImageW(None, self.icone_arquivo, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        self._hicon = hicon or u32.LoadIconW(None, ctypes.c_void_p(32512))
        d = self._dados()
        d.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        d.uCallbackMessage = WM_BANDEJA
        d.hIcon = self._hicon
        d.szTip = self.dica
        s32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(d))
        self._pronto.set()
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_BANDEJA:
                evento = lparam & 0xFFFF
                if evento in (WM_LBUTTONUP, WM_LBUTTONDBLCLK, NIN_BALLOONUSERCLICK):
                    self.ao_abrir()
                elif evento == WM_RBUTTONUP:
                    self._menu()
                return 0
            if msg == WM_COMANDO:
                cmd = wparam & 0xFFFF
                if cmd == _ABRIR:
                    self.ao_abrir()
                elif cmd == _FILA:
                    self.ao_alternar_fila()
                elif cmd == _SAIR:
                    self.ao_sair()
                return 0
            if msg == WM_CLOSE:
                s32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._dados()))
                u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                u32.PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001
            pass
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _menu(self):
        m = u32.CreatePopupMenu()
        u32.AppendMenuW(m, MF_STRING, _ABRIR, "Abrir CapCut Encoder")
        u32.AppendMenuW(m, MF_STRING, _FILA, "Parar a fila" if self.fila_ativa() else "Iniciar a fila")
        u32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        u32.AppendMenuW(m, MF_STRING, _SAIR, "Sair")
        pt = wt.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.SetForegroundWindow(self.hwnd)
        u32.TrackPopupMenu(m, TPM_RIGHTBUTTON, pt.x, pt.y, 0, self.hwnd, None)
        u32.DestroyMenu(m)

    # ---------- chamadas de outras threads ----------
    def notificar(self, titulo: str, texto: str):
        if not self.hwnd:
            return
        d = self._dados()
        d.uFlags = NIF_INFO
        d.szInfoTitle = titulo[:63]
        d.szInfo = texto[:255]
        d.dwInfoFlags = NIIF_INFO
        s32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(d))

    def dica_texto(self, texto: str):
        if not self.hwnd:
            return
        d = self._dados()
        d.uFlags = NIF_TIP
        d.szTip = texto[:127]
        s32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(d))

    def fechar(self):
        if self.hwnd:
            u32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            self._t.join(timeout=3)
