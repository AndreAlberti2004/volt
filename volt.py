# -*- coding: utf-8 -*-
"""
VOLT  |  PC performance menu
=============================
Single-file PySide6 app for Windows (Intel CPU + NVIDIA GPU) that controls the
safe optimization layer of a gaming PC, benchmarks it, analyses the results and
recommends what to do next. Everything it changes is backed up first and can be
restored from the app.

What is REAL (the app does it):
  - Windows tweaks (power plan, Game DVR, fullscreen optimizations, mouse
    acceleration, timer resolution, multimedia scheduler, Nagle, HAGS, ...)
  - NVIDIA GPU control through nvidia-smi (power limit, locked clocks) and
    MSI Afterburner profiles (clock/memory offsets built by you in Afterburner)
  - Benchmarks: synthetic (CPU, memory, disk, timer jitter) and real games
    through PresentMon frametime capture, plus CSV import
  - Analysis, bottleneck detection, rule-based recommendations, exports

What is GUIDED (the app explains, you apply in BIOS / XTU):
  - CPU overclock / undervolt and XMP. Writing CPU voltages from user space
    needs a kernel driver, and those drivers are what anti-cheats flag.

Run:  python volt.py            (as Administrator on Windows)
      python volt.py --demo     (fake hardware + fake data, for looking at the UI)
      python volt.py --dry-run  (real hardware, tweaks are simulated only)
"""

import sys
import os
import io
import re
import csv
import json
import math
import time
import ctypes
import shutil
import platform
import subprocess
import statistics
import tempfile
import threading
import multiprocessing
from datetime import datetime

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

APP_NAME = "VOLT"
APP_VERSION = "2.0.0"
IS_WIN = sys.platform.startswith("win")
ARGS = set(sys.argv[1:])
DEMO = "--demo" in ARGS
DRY_RUN = (not IS_WIN) or ("--dry-run" in ARGS) or DEMO


def _preload_runtime_dlls():
    """Anaconda ships stale MSVC runtime DLLs next to python.exe (for example msvcp140_atomic_wait.dll
    14.29). Windows searches that folder before System32, so Qt 6.11 dies with 'The specified procedure
    could not be found'. Loading the System32 copies first pins them for the whole process."""
    if not IS_WIN:
        return
    sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    for name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll",
                 "msvcp140.dll", "concrt140.dll", "vcomp140.dll"):
        path = os.path.join(sysdir, name)
        if os.path.exists(path):
            try:
                ctypes.WinDLL(path)
            except OSError:
                pass


_preload_runtime_dlls()

QT_BACKEND = None
_qt_errors = []
if "--qt5" not in ARGS:
    try:
        from PySide6.QtCore import (Qt, QTimer, QThread, Signal, QObject, QPoint, QRectF,
                                    QPointF, QSize, QPropertyAnimation, QEasingCurve, Property)
        from PySide6.QtGui import (QColor, QPainter, QPen, QBrush, QFont, QLinearGradient,
                                   QPainterPath, QFontDatabase, QCursor, QGuiApplication)
        from PySide6.QtWidgets import (QApplication, QWidget, QMainWindow, QLabel, QPushButton,
                                       QVBoxLayout, QHBoxLayout, QGridLayout, QFrame, QStackedWidget,
                                       QScrollArea, QSlider, QComboBox, QLineEdit, QTextEdit,
                                       QSizeGrip, QAbstractButton, QSizePolicy, QFileDialog,
                                       QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
                                       QSpinBox, QCheckBox, QProgressBar, QButtonGroup, QInputDialog,
                                       QToolButton, QSpacerItem, QLayout)
        QT_BACKEND = "PySide6"
    except ImportError as _e:
        _qt_errors.append("PySide6: %s" % _e)
if QT_BACKEND is None:
    # Fallback: PyQt5 ships inside Anaconda (Spyder depends on it) and needs no extra install.
    try:
        from PyQt5.QtCore import (Qt, QTimer, QThread, QObject, QPoint, QRectF, QPointF, QSize,
                                  QPropertyAnimation, QEasingCurve)
        from PyQt5.QtCore import pyqtSignal as Signal, pyqtProperty as Property
        from PyQt5.QtGui import (QColor, QPainter, QPen, QBrush, QFont, QLinearGradient,
                                 QPainterPath, QFontDatabase, QCursor, QGuiApplication)
        from PyQt5.QtWidgets import (QApplication, QWidget, QMainWindow, QLabel, QPushButton,
                                     QVBoxLayout, QHBoxLayout, QGridLayout, QFrame, QStackedWidget,
                                     QScrollArea, QSlider, QComboBox, QLineEdit, QTextEdit,
                                     QSizeGrip, QAbstractButton, QSizePolicy, QFileDialog,
                                     QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
                                     QSpinBox, QCheckBox, QProgressBar, QButtonGroup, QInputDialog,
                                     QToolButton, QSpacerItem, QLayout)
        QT_BACKEND = "PyQt5"
    except ImportError as _e:
        _qt_errors.append("PyQt5: %s" % _e)
if QT_BACKEND is None:
    _msg = ("VOLT needs PySide6 or PyQt5 and neither loads:\n  " + "\n  ".join(_qt_errors) +
            "\n\nFix (any one of them):\n  python -m pip install PyQt5\n  python -m pip install PySide6")
    print(_msg)
    if IS_WIN and "--check-deps" not in ARGS:
        try:
            ctypes.windll.user32.MessageBoxW(0, _msg, "VOLT", 0x10)
        except Exception:
            pass
    sys.exit(1)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("VOLT_DATA_DIR") or os.path.join(BASE_DIR, "volt_data")
EXPORT_DIR = os.path.join(DATA_DIR, "exports")
BACKUP_FILE = os.path.join(DATA_DIR, "backup.json")
SIM_FILE = os.path.join(DATA_DIR, "sim_state.json")
RUNS_FILE = os.path.join(DATA_DIR, "runs.json")
PRESETS_FILE = os.path.join(DATA_DIR, "presets.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
HW_FILE = os.path.join(DATA_DIR, "hardware.json")
LOG_FILE = os.path.join(DATA_DIR, "volt.log")

for _d in (DATA_DIR, EXPORT_DIR):
    os.makedirs(_d, exist_ok=True)

if IS_WIN:
    import winreg
    CREATE_NO_WINDOW = 0x08000000
else:
    winreg = None
    CREATE_NO_WINDOW = 0


def log(msg):
    line = "%s  %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# i18n: every key maps to (english, portuguese). Parity is structural.
# ---------------------------------------------------------------------------
LANG = {"code": "en"}

T = {
    # navigation
    "nav.dash": ("DASHBOARD", "PAINEL"),
    "nav.tweaks": ("TWEAKS", "TWEAKS"),
    "nav.gpu": ("GPU", "GPU"),
    "nav.cpu": ("CPU & RAM", "CPU & RAM"),
    "nav.bench": ("BENCHMARK", "BENCHMARK"),
    "nav.analysis": ("ANALYSIS", "ANÁLISE"),
    "nav.presets": ("PRESETS", "PRESETS"),
    "nav.export": ("EXPORT", "EXPORTAR"),
    "nav.settings": ("SETTINGS", "AJUSTES"),
    "app.tagline": ("PC PERFORMANCE MENU", "MENU DE PERFORMANCE DO PC"),

    # status chips
    "st.admin": ("ADMIN", "ADMIN"),
    "st.noadmin": ("NOT ADMIN", "SEM ADMIN"),
    "st.dry": ("DRY RUN", "SIMULAÇÃO"),
    "st.demo": ("DEMO DATA", "DADOS DEMO"),
    "st.timer_on": ("TIMER 0.5 ms", "TIMER 0,5 ms"),
    "st.live": ("LIVE", "AO VIVO"),
    "st.anticheat": ("ANTI-CHEAT: %s", "ANTI-CHEAT: %s"),
    "st.anticheat_none": ("NO ANTI-CHEAT SERVICE FOUND", "NENHUM SERVIÇO ANTI-CHEAT ENCONTRADO"),
    "st.laptop": ("LAPTOP", "NOTEBOOK"),

    # generic
    "ui.apply": ("APPLY", "APLICAR"),
    "ui.revert": ("REVERT", "REVERTER"),
    "ui.on": ("ON", "ON"),
    "ui.off": ("OFF", "OFF"),
    "ui.why": ("WHAT IT DOES", "O QUE FAZ"),
    "ui.evidence": ("EVIDENCE", "EVIDÊNCIA"),
    "ui.risk": ("RISK", "RISCO"),
    "ui.reboot": ("REBOOT", "REINICIAR"),
    "ui.relogin": ("RE-LOGIN", "RELOGAR"),
    "ui.admin_req": ("NEEDS ADMIN", "PRECISA ADMIN"),
    "ui.applied": ("APPLIED", "APLICADO"),
    "ui.not_applied": ("STOCK", "PADRÃO"),
    "ui.unknown": ("UNKNOWN", "DESCONHECIDO"),
    "ui.yes": ("YES", "SIM"),
    "ui.no": ("NO", "NÃO"),
    "ui.ok": ("OK", "OK"),
    "ui.cancel": ("CANCEL", "CANCELAR"),
    "ui.close": ("CLOSE", "FECHAR"),
    "ui.save": ("SAVE", "SALVAR"),
    "ui.delete": ("DELETE", "EXCLUIR"),
    "ui.rescan": ("RESCAN", "REESCANEAR"),
    "ui.refresh": ("REFRESH", "ATUALIZAR"),
    "ui.details": ("DETAILS", "DETALHES"),
    "ui.hide": ("HIDE", "OCULTAR"),
    "ui.none": ("none", "nenhum"),
    "ui.na": ("n/a", "n/d"),
    "ui.copy": ("COPY", "COPIAR"),
    "ui.copied": ("Copied to clipboard.", "Copiado para a área de transferência."),
    "ui.done": ("Done.", "Feito."),
    "ui.error": ("Error", "Erro"),
    "ui.dry_note": ("Dry run: nothing on this PC was changed, the state was simulated.",
                    "Simulação: nada foi alterado neste PC, o estado foi apenas simulado."),
    "ui.est": ("estimate", "estimativa"),

    # evidence levels
    "ev.measured": ("MEASURED", "MEDIDO"),
    "ev.situational": ("SITUATIONAL", "SITUACIONAL"),
    "ev.mixed": ("MIXED", "MISTO"),
    "ev.placebo": ("MOSTLY PLACEBO", "QUASE PLACEBO"),
    "ev.aim": ("AIM / INPUT", "MIRA / INPUT"),
    "ev.measured.d": ("Repeatable gains in independent tests, at least on some systems.",
                      "Ganhos repetíveis em testes independentes, ao menos em alguns sistemas."),
    "ev.situational.d": ("Helps on some setups or games, does nothing on others. Benchmark it.",
                         "Ajuda em alguns setups ou jogos, nada em outros. Faça o benchmark."),
    "ev.mixed.d": ("Tests disagree. It can help or hurt depending on driver and game.",
                   "Os testes divergem. Pode ajudar ou piorar dependendo do driver e do jogo."),
    "ev.placebo.d": ("Popular in tweak guides, rarely measurable. Low risk, low reward.",
                     "Popular em guias de tweak, raramente mensurável. Risco baixo, ganho baixo."),
    "ev.aim.d": ("Changes input feel or consistency, not FPS.",
                 "Muda a sensação ou consistência do input, não o FPS."),

    # risk levels
    "risk.none": ("NONE", "NENHUM"),
    "risk.low": ("LOW", "BAIXO"),
    "risk.med": ("MEDIUM", "MÉDIO"),

    # dashboard
    "dash.hw": ("SYSTEM", "SISTEMA"),
    "dash.status": ("STATUS", "STATUS"),
    "dash.live": ("LIVE MONITOR", "MONITOR AO VIVO"),
    "dash.quick": ("QUICK MODES", "MODOS RÁPIDOS"),
    "dash.tune": ("TUNE LEVEL", "NÍVEL DE TUNE"),
    "dash.tune_d": ("share of the recommended safe tweaks currently applied",
                    "fração dos tweaks seguros recomendados que estão aplicados"),
    "dash.last_run": ("LAST BENCHMARK", "ÚLTIMO BENCHMARK"),
    "dash.no_run": ("No benchmark yet. Go to BENCHMARK and run one before and after tuning.",
                    "Nenhum benchmark ainda. Vá em BENCHMARK e rode um antes e depois do tune."),
    "dash.scanning": ("Scanning hardware...", "Escaneando hardware..."),
    "dash.cpu": ("CPU", "CPU"),
    "dash.gpu": ("GPU", "GPU"),
    "dash.ram": ("RAM", "RAM"),
    "dash.board": ("BOARD", "PLACA"),
    "dash.os": ("OS", "SO"),
    "dash.display": ("DISPLAY", "MONITOR"),
    "dash.power": ("POWER PLAN", "PLANO DE ENERGIA"),
    "dash.xmp": ("XMP", "XMP"),
    "dash.xmp_on": ("likely ON", "provavelmente ON"),
    "dash.xmp_off": ("likely OFF", "provavelmente OFF"),
    "dash.xmp_unk": ("unknown", "desconhecido"),
    "dash.recs": ("TOP RECOMMENDATIONS", "PRINCIPAIS RECOMENDAÇÕES"),
    "dash.recs_none": ("Run a game capture in BENCHMARK to get data-driven recommendations.",
                       "Rode uma captura de jogo em BENCHMARK para receber recomendações baseadas em dados."),

    # live tiles
    "live.cpu": ("CPU LOAD", "CARGA CPU"),
    "live.ram": ("RAM USED", "RAM USADA"),
    "live.gpu": ("GPU LOAD", "CARGA GPU"),
    "live.gtemp": ("GPU TEMP", "TEMP GPU"),
    "live.gclk": ("GPU CLOCK", "CLOCK GPU"),
    "live.gpow": ("GPU POWER", "POTÊNCIA GPU"),
    "live.vram": ("VRAM", "VRAM"),
    "live.mclk": ("MEM CLOCK", "CLOCK MEM"),

    # tweaks page
    "tw.title": ("WINDOWS TWEAKS", "TWEAKS DO WINDOWS"),
    "tw.sub": ("Every change is backed up before it is applied. REVERT restores the original value.",
               "Toda alteração é salva antes de ser aplicada. REVERTER restaura o valor original."),
    "tw.cat.power": ("POWER", "ENERGIA"),
    "tw.cat.game": ("GAMING FEATURES", "RECURSOS DE JOGO"),
    "tw.cat.input": ("INPUT", "INPUT"),
    "tw.cat.timer": ("TIMER", "TIMER"),
    "tw.cat.net": ("NETWORK", "REDE"),
    "tw.cat.visual": ("VISUAL", "VISUAL"),
    "tw.restore_all": ("RESTORE EVERYTHING", "RESTAURAR TUDO"),
    "tw.restore_all_q": ("Revert every tweak VOLT applied and clear the backups?",
                         "Reverter todos os tweaks que o VOLT aplicou e limpar os backups?"),
    "tw.apply_fail": ("Could not apply %s: %s", "Não foi possível aplicar %s: %s"),
    "tw.bg": ("BACKGROUND PROCESSES", "PROCESSOS EM SEGUNDO PLANO"),
    "tw.bg_sub": ("Top consumers right now. Kill only what you recognise.",
                  "Maiores consumidores agora. Encerre só o que você reconhece."),
    "tw.kill": ("KILL", "ENCERRAR"),
    "tw.col.proc": ("PROCESS", "PROCESSO"),
    "tw.col.cpu": ("CPU %", "CPU %"),
    "tw.col.mem": ("RAM MB", "RAM MB"),

    # tweak definitions: name / what / why-evidence / risk
    "tweak.power_plan.n": ("High performance power plan", "Plano de energia Alto desempenho"),
    "tweak.power_plan.w": ("Switches Windows to the Ultimate Performance plan (High performance if it does not exist). The CPU stops downclocking aggressively between frames.",
                           "Muda o Windows para o plano Desempenho máximo (Alto desempenho se não existir). A CPU para de reduzir clock agressivamente entre frames."),
    "tweak.power_plan.r": ("Higher idle power draw and temperatures. Nothing else.",
                           "Maior consumo e temperatura em idle. Nada além disso."),
    "tweak.cpu_min_state.n": ("Minimum CPU state 100%", "Estado mínimo da CPU em 100%"),
    "tweak.cpu_min_state.w": ("Sets the minimum processor state to 100% in the active plan so cores stay at full clock instead of parking and ramping up.",
                              "Define o estado mínimo do processador em 100% no plano ativo para os núcleos ficarem em clock cheio em vez de estacionar e subir."),
    "tweak.cpu_min_state.r": ("Higher idle temperature. Modern CPUs already ramp in microseconds, so gains are small.",
                              "Temperatura maior em idle. CPUs modernas já sobem clock em microssegundos, então o ganho é pequeno."),
    "tweak.usb_suspend.n": ("USB selective suspend off", "Suspensão seletiva de USB off"),
    "tweak.usb_suspend.w": ("Stops Windows from power-gating idle USB devices (mouse, keyboard, audio interface).",
                            "Impede o Windows de cortar energia de dispositivos USB ociosos (mouse, teclado, interface de áudio)."),
    "tweak.usb_suspend.r": ("None for a desktop. Slightly more power on a laptop.",
                            "Nenhum em desktop. Um pouco mais de consumo em notebook."),
    "tweak.pcie_aspm.n": ("PCIe link power management off", "Gerenciamento de energia PCIe off"),
    "tweak.pcie_aspm.w": ("Disables Active State Power Management on the PCIe bus so the GPU link never drops to a low-power state mid-game.",
                          "Desliga o ASPM no barramento PCIe para o link da GPU nunca cair em estado de baixa energia durante o jogo."),
    "tweak.pcie_aspm.r": ("None on a desktop.", "Nenhum em desktop."),
    "tweak.game_dvr.n": ("Game Bar and background recording off", "Game Bar e gravação em segundo plano off"),
    "tweak.game_dvr.w": ("Disables Xbox Game Bar capture and Game DVR. Removes the overlay hook and the background recording buffer from every game.",
                         "Desliga a captura da Xbox Game Bar e o Game DVR. Remove o overlay e o buffer de gravação em segundo plano de todos os jogos."),
    "tweak.game_dvr.r": ("You lose Win+G capture and instant replay.", "Você perde a captura Win+G e o replay instantâneo."),
    "tweak.game_mode.n": ("Windows Game Mode on", "Modo Jogo do Windows on"),
    "tweak.game_mode.w": ("Tells Windows to hold back Windows Update and lower background process priority while a game runs.",
                          "Faz o Windows segurar o Windows Update e reduzir a prioridade de processos em segundo plano enquanto um jogo roda."),
    "tweak.game_mode.r": ("Some games stutter with it on. If a capture shows more stutters, turn it off.",
                          "Alguns jogos engasgam com ele ligado. Se a captura mostrar mais stutters, desligue."),
    "tweak.fse.n": ("Fullscreen optimizations off", "Otimizações de tela cheia off"),
    "tweak.fse.w": ("Forces classic exclusive fullscreen instead of the borderless-style flip model Windows imposes. Some engines get lower latency.",
                    "Força o fullscreen exclusivo clássico em vez do modelo flip estilo borderless que o Windows impõe. Alguns engines ganham latência menor."),
    "tweak.fse.r": ("Alt-tab gets slower. DX12 games ignore it.", "Alt-tab fica mais lento. Jogos DX12 ignoram."),
    "tweak.hags.n": ("Hardware-accelerated GPU scheduling on", "Agendamento de GPU acelerado por hardware on"),
    "tweak.hags.w": ("Lets the GPU manage its own command queue instead of the CPU. Required for DLSS 3 Frame Generation.",
                     "Deixa a GPU gerenciar a própria fila de comandos em vez da CPU. Obrigatório para DLSS 3 Frame Generation."),
    "tweak.hags.r": ("Results vary by driver. Benchmark both ways.", "Resultados variam por driver. Faça benchmark dos dois jeitos."),
    "tweak.mouse_accel.n": ("Mouse acceleration off", "Aceleração do mouse off"),
    "tweak.mouse_accel.w": ("Disables Enhance pointer precision so the same hand movement always produces the same cursor movement. Applied immediately.",
                            "Desliga a precisão aprimorada do ponteiro para o mesmo movimento da mão produzir sempre o mesmo movimento do cursor. Aplica na hora."),
    "tweak.mouse_accel.r": ("None. Most games already bypass it with raw input; the desktop does not.",
                            "Nenhum. A maioria dos jogos já ignora isso com raw input; o desktop não."),
    "tweak.visual_fx.n": ("Visual effects: best performance", "Efeitos visuais: melhor desempenho"),
    "tweak.visual_fx.w": ("Turns off Windows animations, shadows and transparency.",
                          "Desliga animações, sombras e transparência do Windows."),
    "tweak.visual_fx.r": ("Windows looks worse. Zero effect on in-game FPS on modern hardware.",
                          "O Windows fica mais feio. Efeito zero no FPS dentro do jogo em hardware moderno."),
    "tweak.timer_res.n": ("0.5 ms timer resolution (while VOLT runs)", "Resolução de timer 0,5 ms (enquanto o VOLT roda)"),
    "tweak.timer_res.w": ("Asks the kernel for a 0.5 ms scheduler tick instead of 15.6 ms. Sleeps and frame pacing become far more precise. Active only while VOLT is open.",
                          "Pede ao kernel um tick de agendador de 0,5 ms em vez de 15,6 ms. Sleeps e frame pacing ficam bem mais precisos. Ativo só enquanto o VOLT está aberto."),
    "tweak.timer_res.r": ("Slightly higher idle power. On Windows 11 it also needs the global timer tweak below.",
                          "Consumo um pouco maior em idle. No Windows 11 também precisa do tweak de timer global abaixo."),
    "tweak.timer_global.n": ("Windows 11: honour global timer requests", "Windows 11: aceitar pedidos globais de timer"),
    "tweak.timer_global.w": ("Since 11 22H2, Windows ignores timer resolution requests from background windows. This registry flag restores the old behaviour so the 0.5 ms tick applies to the game too.",
                             "Desde o 11 22H2, o Windows ignora pedidos de resolução de timer de janelas em segundo plano. Esta chave restaura o comportamento antigo para o tick de 0,5 ms valer para o jogo também."),
    "tweak.timer_global.r": ("None known. Needs a reboot.", "Nenhum conhecido. Precisa reiniciar."),
    "tweak.mm_scheduler.n": ("Multimedia scheduler: no network throttling", "Agendador multimídia: sem limitação de rede"),
    "tweak.mm_scheduler.w": ("Sets NetworkThrottlingIndex to disabled and SystemResponsiveness to 0 so multimedia threads get full priority and the 10 packets/ms network cap is lifted.",
                             "Define NetworkThrottlingIndex como desativado e SystemResponsiveness em 0 para threads multimídia terem prioridade total e o limite de 10 pacotes/ms ser removido."),
    "tweak.mm_scheduler.r": ("Rare audio glitches under heavy load. Reversible.", "Raros engasgos de áudio sob carga pesada. Reversível."),
    "tweak.nagle.n": ("Nagle's algorithm off", "Algoritmo de Nagle off"),
    "tweak.nagle.w": ("Sets TcpAckFrequency=1 and TCPNoDelay=1 on every network interface so small TCP packets are sent at once instead of being batched.",
                      "Define TcpAckFrequency=1 e TCPNoDelay=1 em cada interface de rede para pacotes TCP pequenos saírem na hora em vez de serem agrupados."),
    "tweak.nagle.r": ("None. Most shooters use UDP and are unaffected.", "Nenhum. A maioria dos shooters usa UDP e não é afetada."),
    "tweak.tcp_tuning.n": ("TCP stack tuning (netsh)", "Ajuste da pilha TCP (netsh)"),
    "tweak.tcp_tuning.w": ("Disables ECN and heuristics, keeps window auto-tuning at normal, enables RSS.",
                           "Desliga ECN e heurísticas, mantém o auto-tuning de janela em normal, ativa RSS."),
    "tweak.tcp_tuning.r": ("Can change throughput on some ISPs. Revert if downloads get slower.",
                           "Pode mudar a vazão em alguns provedores. Reverta se downloads ficarem lentos."),

    # GPU page
    "gpu.title": ("NVIDIA GPU CONTROL", "CONTROLE DA GPU NVIDIA"),
    "gpu.sub": ("Power limit and clock locking go through nvidia-smi (needs admin). Core and memory offsets are applied through your MSI Afterburner profiles.",
                "Limite de potência e trava de clock passam pelo nvidia-smi (precisa admin). Offsets de core e memória são aplicados pelos seus perfis do MSI Afterburner."),
    "gpu.none": ("No NVIDIA GPU detected (nvidia-smi not found). Install the NVIDIA driver.",
                 "Nenhuma GPU NVIDIA detectada (nvidia-smi não encontrado). Instale o driver NVIDIA."),
    "gpu.pl": ("POWER LIMIT", "LIMITE DE POTÊNCIA"),
    "gpu.pl_w": ("Raises the board power cap so the GPU holds boost clocks longer under load. This is the single most effective GPU tweak when the card is power-limited.",
                 "Aumenta o teto de potência da placa para a GPU segurar clocks de boost por mais tempo sob carga. É o tweak de GPU mais eficaz quando a placa está limitada por potência."),
    "gpu.pl_r": ("More heat and noise. Cannot exceed the vendor's max limit.",
                 "Mais calor e ruído. Não passa do limite máximo do fabricante."),
    "gpu.lock": ("LOCK CLOCKS AT MAX BOOST", "TRAVAR CLOCKS NO BOOST MÁXIMO"),
    "gpu.lock_w": ("Pins the graphics clock to its maximum instead of letting it ramp. Removes the small clock ramp latency when load jumps, improving frametime consistency.",
                   "Fixa o clock gráfico no máximo em vez de deixá-lo variar. Remove a pequena latência de subida de clock quando a carga salta, melhorando a consistência de frametime."),
    "gpu.lock_r": ("Higher idle power and temperature. Reset when done.",
                   "Mais consumo e temperatura em idle. Resete quando terminar."),
    "gpu.ab": ("MSI AFTERBURNER PROFILE", "PERFIL DO MSI AFTERBURNER"),
    "gpu.ab_w": ("Applies one of the five profiles you saved in Afterburner (core offset, memory offset, voltage curve, fan curve). VOLT cannot write offsets itself; Afterburner's driver does it safely.",
                 "Aplica um dos cinco perfis que você salvou no Afterburner (offset de core, de memória, curva de tensão, curva de fan). O VOLT não escreve offsets sozinho; o driver do Afterburner faz isso com segurança."),
    "gpu.ab_missing": ("MSI Afterburner not found. Install it and save profiles 1-5.",
                       "MSI Afterburner não encontrado. Instale e salve os perfis 1-5."),
    "gpu.ab_found": ("Afterburner found at %s", "Afterburner encontrado em %s"),
    "gpu.apply_pl": ("SET POWER LIMIT", "APLICAR LIMITE"),
    "gpu.reset_pl": ("RESET TO DEFAULT", "VOLTAR AO PADRÃO"),
    "gpu.profile": ("PROFILE %d", "PERFIL %d"),
    "gpu.howto": ("HOW TO BUILD A SAFE OC PROFILE", "COMO MONTAR UM PERFIL DE OC SEGURO"),
    "gpu.howto_t": ("1. In Afterburner raise Power Limit and Temp Limit to max.\n"
                    "2. Core clock: +50 MHz at a time. Run a 10 min game capture in VOLT after each step. Stop at the first crash or artifact, then back off 30 MHz.\n"
                    "3. Memory clock: +100 MHz at a time. Watch 1% lows: GDDR6/6X has error correction, so past a point FPS DROPS while nothing crashes. That drop is your limit.\n"
                    "4. Fan curve: keep the core under 75 C for consistent boost.\n"
                    "5. Save as Profile 1. VOLT can apply it from here.\n"
                    "Typical safe range: +100 to +200 core, +500 to +1000 memory. Gains: 3 to 8% FPS.",
                    "1. No Afterburner suba Power Limit e Temp Limit ao máximo.\n"
                    "2. Core clock: +50 MHz por vez. Rode uma captura de jogo de 10 min no VOLT a cada passo. Pare no primeiro crash ou artefato e recue 30 MHz.\n"
                    "3. Memory clock: +100 MHz por vez. Olhe os 1% lows: GDDR6/6X tem correção de erro, então a partir de um ponto o FPS CAI sem nada travar. Essa queda é seu limite.\n"
                    "4. Curva de fan: mantenha o core abaixo de 75 C para boost consistente.\n"
                    "5. Salve como Perfil 1. O VOLT aplica daqui.\n"
                    "Faixa típica segura: +100 a +200 core, +500 a +1000 memória. Ganho: 3 a 8% de FPS."),
    "gpu.nvcp": ("NVIDIA CONTROL PANEL (manual)", "PAINEL DE CONTROLE NVIDIA (manual)"),
    "gpu.nvcp_t": ("Set once, per game or globally:\n"
                   "- Power management mode: Prefer maximum performance\n"
                   "- Low Latency Mode: On (Ultra only if the game has no Reflex)\n"
                   "- Vertical sync: Off (use Reflex or an in-game cap instead)\n"
                   "- Texture filtering quality: High performance\n"
                   "- Shader cache size: 10 GB (avoids stutter from recompiles)",
                   "Configure uma vez, por jogo ou global:\n"
                   "- Modo de gerenciamento de energia: Preferir desempenho máximo\n"
                   "- Modo de baixa latência: Ligado (Ultra só se o jogo não tem Reflex)\n"
                   "- Sincronização vertical: Desligada (use Reflex ou cap no jogo)\n"
                   "- Qualidade de filtragem de textura: Alto desempenho\n"
                   "- Tamanho do cache de shader: 10 GB (evita stutter por recompilação)"),
    "gpu.driver": ("DRIVER", "DRIVER"),
    "gpu.laptop_pl": ("Laptop GPU: the power limit is managed by the OEM firmware (Dynamic Boost), nvidia-smi cannot change it. Use the OEM performance mode instead.",
                      "GPU de notebook: o limite de potência é gerenciado pelo firmware do fabricante (Dynamic Boost), o nvidia-smi não consegue mudar. Use o modo performance do fabricante."),
    "gpu.default": ("default", "padrão"),
    "gpu.range": ("range", "faixa"),

    # CPU page
    "cpu.title": ("CPU & RAM  |  GUIDED", "CPU & RAM  |  GUIADO"),
    "cpu.sub": ("VOLT does not write CPU voltages. That needs a kernel driver, and kernel drivers are what FACEIT and Vanguard flag. It reads your hardware and tells you exactly what to change in BIOS or Intel XTU.",
                "O VOLT não escreve tensões de CPU. Isso exige driver de kernel, e driver de kernel é o que FACEIT e Vanguard sinalizam. Ele lê seu hardware e diz exatamente o que mudar na BIOS ou no Intel XTU."),
    "cpu.what": ("WHAT OVERCLOCKING ACTUALLY DOES", "O QUE O OVERCLOCK REALMENTE FAZ"),
    "cpu.what_t": ("A CPU runs at base clock x multiplier. Overclocking raises the multiplier (ratio) and, to keep it stable, the voltage (Vcore). More voltage means more heat, and heat is what makes the chip throttle or degrade.\n"
                   "Undervolting goes the other way: lower voltage at the SAME clock. Less heat, so the chip holds its boost clock longer. On modern Intel chips undervolting usually gives MORE real FPS than overclocking, with zero risk to the silicon.\n"
                   "Games rarely use all cores. What matters is the clock of the 2 to 4 busiest cores, memory latency, and thermals. That is why XMP and cooling beat a +200 MHz all-core OC.",
                   "A CPU roda em clock base x multiplicador. Overclock sobe o multiplicador (ratio) e, para manter estável, a tensão (Vcore). Mais tensão é mais calor, e calor é o que faz o chip limitar clock ou degradar.\n"
                   "Undervolt vai na direção oposta: menos tensão no MESMO clock. Menos calor, então o chip segura o boost por mais tempo. Em Intel moderno, undervolt costuma dar MAIS FPS real do que overclock, com risco zero ao silício.\n"
                   "Jogos raramente usam todos os núcleos. O que importa é o clock dos 2 a 4 núcleos mais ocupados, a latência da memória e a temperatura. Por isso XMP e refrigeração ganham de um OC all-core de +200 MHz."),
    "cpu.yours": ("FOR YOUR CPU", "PARA A SUA CPU"),
    "cpu.gen_13_14": ("Intel 13th/14th gen (Raptor Lake): these chips degraded under high voltage in 2023-2024. Update BIOS to microcode 0x12B or newer and load Intel Default Settings. Do NOT raise Vcore. Do an adaptive undervolt (-0.05 to -0.10 V offset), set IccMax to 307 A, PL1/PL2 to 253 W. That keeps 5.5+ GHz boost cool and safe.",
                    "Intel 13a/14a geração (Raptor Lake): esses chips degradaram sob tensão alta em 2023-2024. Atualize a BIOS para microcódigo 0x12B ou mais novo e carregue Intel Default Settings. NÃO suba o Vcore. Faça undervolt adaptativo (offset de -0,05 a -0,10 V), IccMax em 307 A, PL1/PL2 em 253 W. Isso mantém boost de 5,5+ GHz frio e seguro."),
    "cpu.gen_12": ("Intel 12th gen (Alder Lake): robust silicon. Adaptive undervolt -0.05 to -0.10 V first. If temps allow, P-core ratio +1 to +2 with LLC at a medium level. E-cores: leave stock.",
                   "Intel 12a geração (Alder Lake): silício robusto. Undervolt adaptativo de -0,05 a -0,10 V primeiro. Se a temperatura permitir, ratio dos P-cores +1 a +2 com LLC em nível médio. E-cores: deixe stock."),
    "cpu.gen_ultra": ("Intel Core Ultra (Arrow Lake): no hyper-threading, memory latency is the weak spot. Priority 1 is fast DDR5 (6400+ CUDIMM if the board supports it) and the die-to-die and NGU clocks in BIOS (D2D 32x, NGU 32x is the common safe bump). Undervolt via XTU works; all-core OC gains little in games.",
                     "Intel Core Ultra (Arrow Lake): sem hyper-threading, a latência de memória é o ponto fraco. Prioridade 1 é DDR5 rápida (6400+ CUDIMM se a placa suportar) e os clocks die-to-die e NGU na BIOS (D2D 32x, NGU 32x é o ajuste seguro comum). Undervolt via XTU funciona; OC all-core ganha pouco em jogos."),
    "cpu.gen_old": ("Intel 10th/11th gen or older: classic OC works. Raise all-core ratio 1 step at a time with a fixed Vcore, LLC medium, stop when temps under load pass 85 C.",
                    "Intel 10a/11a geração ou anterior: OC clássico funciona. Suba o ratio all-core 1 passo por vez com Vcore fixo, LLC médio, pare quando a temperatura sob carga passar de 85 C."),
    "cpu.gen_mobile": ("Laptop CPU (H / U / P series). Two things differ from a desktop: the OEM BIOS usually locks undervolting and hides XMP, and the cooling is the real limit. The desktop Raptor Lake degradation issue does not apply to mobile chips. What actually works: the OEM performance mode (HP Omen Gaming Hub / Command Center, Lenovo Vantage, ASUS Armoury Crate), Windows power mode on Best performance, always plugged in, discrete GPU / MUX mode if the app offers it (lower latency than hybrid graphics), max fans or a cooling pad. Try XTU: if the voltage offset is greyed out, the BIOS locks it and there is nothing to do there. Repaste only if package temps sit above 95 C under game load.",
                       "CPU de notebook (série H / U / P). Duas coisas mudam em relação a desktop: a BIOS do fabricante geralmente trava undervolt e esconde o XMP, e a refrigeração é o limite real. O problema de degradação do Raptor Lake de desktop não se aplica a chips mobile. O que funciona de verdade: o modo performance do fabricante (HP Omen Gaming Hub / Command Center, Lenovo Vantage, ASUS Armoury Crate), modo de energia do Windows em Melhor desempenho, sempre na tomada, modo GPU dedicada / MUX se o app oferecer (latência menor que gráficos híbridos), fans no máximo ou base refrigerada. Tente o XTU: se o offset de tensão estiver cinza, a BIOS trava e não há o que fazer ali. Repaste só se o package passar de 95 C em jogo."),
    "cpu.xmp_laptop": ("Laptop: the memory speed is set by the CPU's memory controller, not by XMP (13th gen H tops out at DDR5-5200 even with 5600 sticks). OEM BIOS almost never exposes XMP. Nothing to gain here.",
                       "Notebook: a velocidade da memória é definida pelo controlador da CPU, não pelo XMP (13a geração H para em DDR5-5200 mesmo com pentes 5600). BIOS de fabricante quase nunca expõe XMP. Nada a ganhar aqui."),
    "cpu.gen_unknown": ("Could not identify the generation. Undervolting via offset is safe on any Intel chip since 2015; start at -0.05 V.",
                        "Não deu para identificar a geração. Undervolt via offset é seguro em qualquer Intel desde 2015; comece em -0,05 V."),
    "cpu.ram": ("MEMORY", "MEMÓRIA"),
    "cpu.ram_t": ("Configured %s MT/s  |  rated %s MT/s  |  %s installed", "Configurada %s MT/s  |  nominal %s MT/s  |  %s instalada"),
    "cpu.xmp_off": ("Your RAM is running BELOW its rated speed. Enable XMP in BIOS (Ai Tweaker / OC / Extreme Memory Profile). Biggest free gain in CPU-bound games like CS2: +10 to +20% FPS and better 1% lows.",
                    "Sua RAM está rodando ABAIXO da velocidade nominal. Ative o XMP na BIOS (Ai Tweaker / OC / Extreme Memory Profile). Maior ganho gratuito em jogos limitados por CPU como CS2: +10 a +20% de FPS e melhores 1% lows."),
    "cpu.xmp_on": ("RAM is at its rated speed. Next step, if you want it: tighten primary timings one step (tCL, tRCD, tRP) and raise tREFI. Gains 2 to 5% in CPU-bound games, needs a MemTest86 pass.",
                   "A RAM está na velocidade nominal. Próximo passo, se quiser: apertar os timings primários em um passo (tCL, tRCD, tRP) e subir tREFI. Ganho de 2 a 5% em jogos limitados por CPU, precisa de um passe no MemTest86."),
    "cpu.steps": ("STEP BY STEP (XTU, no reboot)", "PASSO A PASSO (XTU, sem reiniciar)"),
    "cpu.steps_t": ("1. Install Intel Extreme Tuning Utility. Open Advanced Tuning > Core.\n"
                    "2. Core Voltage Offset: -0.050 V. Apply.\n"
                    "3. Run the VOLT CPU benchmark (3 min). Then 10 minutes of your game.\n"
                    "4. Stable? Go -0.075, then -0.100, then -0.125. Crash, freeze or WHEA error = go back one step and keep it.\n"
                    "5. Compare package temperature and clock under load before/after in the VOLT capture. Expect 5 to 15 C lower and a higher sustained clock.\n"
                    "6. Once the value is found, set the same offset in BIOS so it survives without XTU running.",
                    "1. Instale o Intel Extreme Tuning Utility. Abra Advanced Tuning > Core.\n"
                    "2. Core Voltage Offset: -0,050 V. Aplique.\n"
                    "3. Rode o benchmark de CPU do VOLT (3 min). Depois 10 minutos do seu jogo.\n"
                    "4. Estável? Vá para -0,075, depois -0,100, depois -0,125. Crash, travamento ou erro WHEA = volte um passo e fique nele.\n"
                    "5. Compare temperatura do package e clock sob carga antes/depois na captura do VOLT. Espere 5 a 15 C a menos e clock sustentado maior.\n"
                    "6. Achou o valor? Coloque o mesmo offset na BIOS para valer sem o XTU aberto."),
    "cpu.signs": ("WARNING SIGNS", "SINAIS DE ALERTA"),
    "cpu.signs_t": ("- Package temp above 95 C under game load: cooling problem, fix before anything else.\n"
                    "- WHEA-Logger event 19 in Event Viewer: undervolt too aggressive.\n"
                    "- Games crash on shader compile only: memory (XMP) unstable, not the core.\n"
                    "- Clock under load far below the boost spec: power or thermal limit, check PL1/PL2 and the cooler.",
                    "- Temp do package acima de 95 C em jogo: problema de refrigeração, resolva antes de tudo.\n"
                    "- Evento WHEA-Logger 19 no Visualizador de Eventos: undervolt agressivo demais.\n"
                    "- Jogo só crasha na compilação de shader: memória (XMP) instável, não o core.\n"
                    "- Clock sob carga bem abaixo do boost de spec: limite de potência ou térmico, cheque PL1/PL2 e o cooler."),
    "cpu.open_xtu": ("OPEN INTEL XTU", "ABRIR INTEL XTU"),
    "cpu.xtu_missing": ("Intel XTU not found. Download it from intel.com (search: Extreme Tuning Utility).",
                        "Intel XTU não encontrado. Baixe em intel.com (busque: Extreme Tuning Utility)."),

    # benchmark page
    "bench.title": ("BENCHMARK", "BENCHMARK"),
    "bench.sub": ("Run the same test before and after every change. One change at a time, or you will not know what helped.",
                  "Rode o mesmo teste antes e depois de cada mudança. Uma mudança por vez, senão você não sabe o que ajudou."),
    "bench.synth": ("SYNTHETIC", "SINTÉTICO"),
    "bench.synth_d": ("CPU single/multi-thread, memory bandwidth, disk, timer jitter. About 25 s. Scores are relative: compare only on this PC.",
                      "CPU single/multi-thread, banda de memória, disco, jitter de timer. Uns 25 s. Pontuações são relativas: compare só neste PC."),
    "bench.run_synth": ("RUN SYNTHETIC", "RODAR SINTÉTICO"),
    "bench.game": ("GAME CAPTURE (PresentMon)", "CAPTURA DE JOGO (PresentMon)"),
    "bench.game_d": ("Records real frametimes of a running game with Intel PresentMon. Start the game, load a repeatable scene (CS2: workshop map 'FPS Benchmark'), then capture.",
                     "Grava frametimes reais de um jogo aberto com o Intel PresentMon. Abra o jogo, carregue uma cena repetível (CS2: mapa da workshop 'FPS Benchmark'), depois capture."),
    "bench.process": ("PROCESS", "PROCESSO"),
    "bench.seconds": ("SECONDS", "SEGUNDOS"),
    "bench.label": ("LABEL", "RÓTULO"),
    "bench.label_ph": ("e.g. before tune / after XMP", "ex.: antes do tune / depois do XMP"),
    "bench.capture": ("CAPTURE", "CAPTURAR"),
    "bench.stop": ("STOP", "PARAR"),
    "bench.pm_missing": ("PresentMon.exe not found. Download the console build from github.com/GameTechDev/PresentMon and put it in volt_data/ or set the path in SETTINGS.",
                         "PresentMon.exe não encontrado. Baixe a versão console em github.com/GameTechDev/PresentMon e coloque em volt_data/ ou defina o caminho em AJUSTES."),
    "bench.pm_found": ("PresentMon: %s", "PresentMon: %s"),
    "bench.import": ("IMPORT CSV", "IMPORTAR CSV"),
    "bench.import_d": ("PresentMon or CapFrameX CSV export.", "Exportação CSV do PresentMon ou CapFrameX."),
    "bench.manual": ("MANUAL ENTRY", "ENTRADA MANUAL"),
    "bench.manual_d": ("Type avg FPS and 1% low from any in-game benchmark (CS2 FPS Benchmark map shows both).",
                       "Digite o FPS médio e o 1% low de qualquer benchmark do jogo (o mapa FPS Benchmark do CS2 mostra os dois)."),
    "bench.avg": ("AVG FPS", "FPS MÉDIO"),
    "bench.low1": ("1% LOW", "1% LOW"),
    "bench.add_manual": ("ADD RUN", "ADICIONAR"),
    "bench.runs": ("RUNS", "RODADAS"),
    "bench.col.when": ("WHEN", "QUANDO"),
    "bench.col.type": ("TYPE", "TIPO"),
    "bench.col.label": ("LABEL", "RÓTULO"),
    "bench.col.avg": ("AVG", "MÉDIA"),
    "bench.col.low1": ("1% LOW", "1% LOW"),
    "bench.col.low01": ("0.1% LOW", "0,1% LOW"),
    "bench.col.stut": ("STUTTERS/MIN", "STUTTERS/MIN"),
    "bench.col.score": ("SCORE", "SCORE"),
    "bench.running": ("Running %s...", "Rodando %s..."),
    "bench.cpu1": ("CPU SINGLE", "CPU SINGLE"),
    "bench.cpun": ("CPU MULTI", "CPU MULTI"),
    "bench.mem": ("MEMORY GB/s", "MEMÓRIA GB/s"),
    "bench.disk": ("DISK MB/s", "DISCO MB/s"),
    "bench.jitter": ("TIMER p99 / res ms", "TIMER p99 / res ms"),
    "bench.total": ("TOTAL", "TOTAL"),
    "bench.no_frames": ("No frames captured. Is the process name right and the game in focus?",
                        "Nenhum frame capturado. O nome do processo está certo e o jogo em foco?"),
    "bench.saved": ("Run saved: %s", "Rodada salva: %s"),
    "bench.game_ph": ("cs2.exe", "cs2.exe"),
    "bench.type.synthetic": ("synthetic", "sintético"),
    "bench.type.game": ("game", "jogo"),
    "bench.type.import": ("import", "importado"),
    "bench.type.manual": ("manual", "manual"),
    "bench.demo_capture": ("Demo mode: generating a fake capture.", "Modo demo: gerando uma captura falsa."),

    # analysis page
    "ana.title": ("ANALYSIS", "ANÁLISE"),
    "ana.sub": ("Pick a run. VOLT computes the frametime statistics, finds the bottleneck and turns it into recommendations.",
                "Escolha uma rodada. O VOLT calcula as estatísticas de frametime, acha o gargalo e transforma em recomendações."),
    "ana.run": ("RUN", "RODADA"),
    "ana.vs": ("COMPARE WITH", "COMPARAR COM"),
    "ana.kpi.avg": ("AVG FPS", "FPS MÉDIO"),
    "ana.kpi.low1": ("1% LOW", "1% LOW"),
    "ana.kpi.low01": ("0.1% LOW", "0,1% LOW"),
    "ana.kpi.p99": ("FRAMETIME p99", "FRAMETIME p99"),
    "ana.kpi.stut": ("STUTTERS / MIN", "STUTTERS / MIN"),
    "ana.kpi.cons": ("CONSISTENCY", "CONSISTÊNCIA"),
    "ana.cons_d": ("1% low as a share of average. Above 70% is smooth, below 50% feels stuttery.",
                   "1% low como fração da média. Acima de 70% é suave, abaixo de 50% parece engasgado."),
    "ana.chart": ("FRAMETIMES (ms)", "FRAMETIMES (ms)"),
    "ana.hist": ("DISTRIBUTION", "DISTRIBUIÇÃO"),
    "ana.bottleneck": ("BOTTLENECK", "GARGALO"),
    "ana.recs": ("RECOMMENDATIONS", "RECOMENDAÇÕES"),
    "ana.no_runs": ("No runs yet.", "Nenhuma rodada ainda."),
    "ana.delta": ("DELTA", "DELTA"),
    "ana.sensors": ("DURING THE RUN", "DURANTE A RODADA"),
    "ana.cpu_bound": ("CPU-BOUND", "LIMITADO POR CPU"),
    "ana.gpu_bound": ("GPU-BOUND", "LIMITADO POR GPU"),
    "ana.balanced": ("BALANCED", "EQUILIBRADO"),
    "ana.unknown_b": ("NO SENSOR DATA", "SEM DADOS DE SENSOR"),
    "ana.cpu_bound_d": ("GPU load averaged %d%% while CPU sat at %d%%. The GPU is waiting for the CPU. Graphics settings will not help; CPU clock, RAM speed and background load will.",
                        "A carga da GPU ficou em %d%% enquanto a CPU ficou em %d%%. A GPU está esperando a CPU. Configurações gráficas não ajudam; clock da CPU, velocidade da RAM e carga em segundo plano ajudam."),
    "ana.gpu_bound_d": ("GPU load averaged %d%%. The GPU is the limit. Lower render resolution or heavy settings, raise power limit, or overclock the GPU.",
                        "A carga da GPU ficou em %d%%. A GPU é o limite. Reduza a resolução de renderização ou configurações pesadas, suba o limite de potência ou faça OC na GPU."),
    "ana.balanced_d": ("GPU at %d%%, CPU at %d%%. Neither side is saturated; frame pacing and background load matter more than raw clocks here.",
                       "GPU em %d%%, CPU em %d%%. Nenhum lado está saturado; frame pacing e carga em segundo plano importam mais que clock bruto aqui."),
    "ana.unknown_d": ("This run has no sensor samples (manual or imported). Capture with PresentMon to get bottleneck detection.",
                      "Esta rodada não tem amostras de sensor (manual ou importada). Capture com PresentMon para ter detecção de gargalo."),
    "ana.synth_note": ("Synthetic run. Compare the sub-scores against another synthetic run; recommendations come from game captures.",
                       "Rodada sintética. Compare os sub-scores com outra rodada sintética; as recomendações vêm de capturas de jogo."),
    "ana.sev.high": ("HIGH", "ALTA"),
    "ana.sev.med": ("MEDIUM", "MÉDIA"),
    "ana.sev.low": ("LOW", "BAIXA"),
    "ana.gain": ("expected gain", "ganho esperado"),
    "ana.how": ("HOW", "COMO"),
    "ana.why": ("WHY", "POR QUÊ"),

    # recommendations (title, why template, how, gain)
    "rec.xmp.t": ("Enable XMP", "Ativar XMP"),
    "rec.xmp.y": ("RAM configured at %s MT/s, rated %s MT/s.", "RAM configurada em %s MT/s, nominal %s MT/s."),
    "rec.xmp.h": ("BIOS > Ai Tweaker / OC Tweaker > XMP Profile 1. Save and reboot. Then re-run the capture.",
                  "BIOS > Ai Tweaker / OC Tweaker > XMP Profile 1. Salve e reinicie. Depois refaça a captura."),
    "rec.xmp.g": ("+10 to +20% in CPU-bound games", "+10 a +20% em jogos limitados por CPU"),
    "rec.cpu_bound.t": ("You are CPU-bound: tune the CPU side", "Você está limitado por CPU: ajuste o lado da CPU"),
    "rec.cpu_bound.y": ("GPU load %d%%, CPU load %d%% during the run.", "Carga da GPU %d%%, carga da CPU %d%% durante a rodada."),
    "rec.cpu_bound.h": ("Undervolt for higher sustained clocks (CPU & RAM tab), close background apps, apply the POWER tweaks, lower CPU-heavy settings (shadows, physics, crowd density).",
                        "Undervolt para clock sustentado maior (aba CPU & RAM), feche apps em segundo plano, aplique os tweaks de ENERGIA, reduza configurações pesadas de CPU (sombras, física, densidade de NPCs)."),
    "rec.cpu_bound.g": ("+5 to +15% avg, larger on 1% lows", "+5 a +15% na média, mais nos 1% lows"),
    "rec.gpu_bound.t": ("You are GPU-bound: raise power limit or lower load", "Você está limitado por GPU: suba o limite de potência ou reduza a carga"),
    "rec.gpu_bound.y": ("GPU load %d%% during the run.", "Carga da GPU %d%% durante a rodada."),
    "rec.gpu_bound.h": ("GPU tab: set power limit to max and lock clocks. Then an Afterburner profile with +core/+mem. In game: lower resolution scale or the heaviest setting.",
                        "Aba GPU: limite de potência no máximo e trave os clocks. Depois um perfil do Afterburner com +core/+mem. No jogo: reduza a escala de resolução ou a configuração mais pesada."),
    "rec.gpu_bound.g": ("+3 to +8% from OC, more from settings", "+3 a +8% com OC, mais com configurações"),
    "rec.gpu_power.t": ("GPU is power-limited", "GPU limitada por potência"),
    "rec.gpu_power.y": ("Average draw %d W against a %d W limit with clocks %d MHz below max boost.",
                        "Consumo médio de %d W contra limite de %d W com clocks %d MHz abaixo do boost máximo."),
    "rec.gpu_power.h": ("GPU tab: raise the power limit to the maximum the card allows.",
                        "Aba GPU: suba o limite de potência ao máximo que a placa permite."),
    "rec.gpu_power.g": ("+3 to +7%", "+3 a +7%"),
    "rec.gpu_hot.t": ("GPU is running hot", "GPU está quente"),
    "rec.gpu_hot.y": ("Peak GPU temperature %d C.", "Pico de temperatura da GPU %d C."),
    "rec.gpu_hot.h": ("More aggressive fan curve in Afterburner, better case airflow, or repaste if the card is old. Boost clocks drop above ~83 C.",
                      "Curva de fan mais agressiva no Afterburner, melhor fluxo de ar no gabinete, ou repaste se a placa é antiga. O boost cai acima de ~83 C."),
    "rec.gpu_hot.g": ("stable boost, +2 to +5%", "boost estável, +2 a +5%"),
    "rec.stutter.t": ("Stutter: frametime spikes", "Stutter: picos de frametime"),
    "rec.stutter.y": ("%d stutters per minute, 1%% low is %d%% of the average.", "%d stutters por minuto, 1%% low é %d%% da média."),
    "rec.stutter.h": ("Apply TIMER tweaks, kill background processes, disable Game Mode if it is on, set the NVIDIA shader cache to 10 GB, and make sure the game is on an SSD. Re-capture.",
                      "Aplique os tweaks de TIMER, encerre processos em segundo plano, desligue o Modo Jogo se estiver ligado, cache de shader NVIDIA em 10 GB e confirme que o jogo está em SSD. Recapture."),
    "rec.stutter.g": ("smoother, 1% lows +10 to +30%", "mais suave, 1% lows +10 a +30%"),
    "rec.cap.t": ("Cap FPS for lower input latency", "Limite o FPS para menor latência de input"),
    "rec.cap.y": ("Average %d FPS on a %d Hz display with the GPU at %d%%.", "Média de %d FPS num monitor de %d Hz com a GPU em %d%%."),
    "rec.cap.h": ("Enable NVIDIA Reflex (On + Boost) if the game has it. Otherwise cap in-game a bit below what the GPU can do (CS2: fps_max) to keep the render queue empty.",
                  "Ative NVIDIA Reflex (On + Boost) se o jogo tem. Senão, limite no jogo um pouco abaixo do que a GPU entrega (CS2: fps_max) para manter a fila de render vazia."),
    "rec.cap.g": ("-5 to -15 ms input latency", "-5 a -15 ms de latência de input"),
    "rec.refresh.t": ("FPS below display refresh", "FPS abaixo da taxa do monitor"),
    "rec.refresh.y": ("Average %d FPS, display %d Hz.", "Média de %d FPS, monitor de %d Hz."),
    "rec.refresh.h": ("Follow the bottleneck recommendation above first; if still below, lower settings until 1%% lows sit above the refresh rate.",
                      "Siga primeiro a recomendação de gargalo acima; se ainda ficar abaixo, reduza configurações até os 1%% lows ficarem acima da taxa do monitor."),
    "rec.refresh.g": ("no tearing, full motion clarity", "sem tearing, clareza de movimento total"),
    "rec.tweak.t": ("Apply: %s", "Aplicar: %s"),
    "rec.tweak.y": ("Not applied yet. Evidence level: %s.", "Ainda não aplicado. Nível de evidência: %s."),
    "rec.tweak.h": ("TWEAKS tab, toggle it on.", "Aba TWEAKS, ligue o toggle."),
    "rec.tweak.g": ("small, depends on system", "pequeno, depende do sistema"),
    "rec.anticheat.t": ("Anti-cheat present: avoid driver-based OC tools", "Anti-cheat presente: evite ferramentas de OC com driver"),
    "rec.anticheat.y": ("Detected: %s.", "Detectado: %s."),
    "rec.anticheat.h": ("Keep CPU tuning in BIOS/XTU and GPU tuning in Afterburner. Do not run tools that load WinRing0 or similar drivers while these are active.",
                        "Mantenha o tune de CPU na BIOS/XTU e o de GPU no Afterburner. Não rode ferramentas que carregam WinRing0 ou drivers parecidos com esses ativos."),
    "rec.anticheat.g": ("no ban risk", "sem risco de ban"),
    "rec.raptor.t": ("Raptor Lake: check microcode, do not raise voltage", "Raptor Lake: confira o microcódigo, não suba a tensão"),
    "rec.raptor.y": ("Detected %s.", "Detectado %s."),
    "rec.raptor.h": ("BIOS with microcode 0x12B+, Intel Default Settings, then undervolt offset -0.05 V. See CPU & RAM tab.",
                     "BIOS com microcódigo 0x12B+, Intel Default Settings, depois undervolt offset -0,05 V. Veja a aba CPU & RAM."),
    "rec.raptor.g": ("longevity, cooler boost", "longevidade, boost mais frio"),
    "rec.cpu_hot.t": ("CPU package is hot", "Package da CPU está quente"),
    "rec.cpu_hot.y": ("Peak CPU package temperature %d C.", "Pico de temperatura do package da CPU %d C."),
    "rec.cpu_hot.h": ("Undervolt first (CPU & RAM tab). Check cooler mount and fan curve. Above 95 C the chip throttles clocks.",
                      "Undervolt primeiro (aba CPU & RAM). Confira a montagem do cooler e a curva de fan. Acima de 95 C o chip corta clock."),
    "rec.cpu_hot.g": ("+3 to +10% sustained clock", "+3 a +10% de clock sustentado"),
    "rec.laptop.t": ("Laptop: use the OEM performance mode", "Notebook: use o modo performance do fabricante"),
    "rec.laptop.y": ("Laptop detected (%s). OEM firmware controls CPU power limits, GPU power and fans; Windows tweaks alone cannot raise them.",
                     "Notebook detectado (%s). O firmware do fabricante controla limites de potência da CPU, potência da GPU e fans; tweaks do Windows sozinhos não sobem isso."),
    "rec.laptop.h": ("OEM app (HP Omen Gaming Hub / Command Center, Lenovo Vantage, ASUS Armoury Crate): Performance mode and max fans. Windows Settings > Power: Best performance. Keep it plugged in. If the app offers discrete GPU / MUX mode, enable it.",
                     "App do fabricante (HP Omen Gaming Hub / Command Center, Lenovo Vantage, ASUS Armoury Crate): modo Performance e fans no máximo. Configurações do Windows > Energia: Melhor desempenho. Mantenha na tomada. Se o app oferecer modo GPU dedicada / MUX, ative."),
    "rec.laptop.g": ("+10 to +25% over the default OEM profile", "+10 a +25% sobre o perfil padrão do fabricante"),
    "rec.good.t": ("Nothing urgent", "Nada urgente"),
    "rec.good.y": ("Consistency %d%%, %d stutters per minute, no bottleneck flags.", "Consistência de %d%%, %d stutters por minuto, sem sinal de gargalo."),
    "rec.good.h": ("Change one thing at a time and re-capture to confirm it helped.", "Mude uma coisa por vez e recapture para confirmar que ajudou."),
    "rec.good.g": ("keep it", "mantenha"),

    # presets page
    "pre.title": ("MODES & PRESETS", "MODOS & PRESETS"),
    "pre.sub": ("A mode is a set of tweaks plus GPU settings applied together. Built-in modes cannot be edited; save your own from the current state.",
                "Um modo é um conjunto de tweaks mais ajustes de GPU aplicados juntos. Modos internos não podem ser editados; salve os seus a partir do estado atual."),
    "pre.builtin": ("BUILT-IN MODES", "MODOS INTERNOS"),
    "pre.custom": ("YOUR PRESETS", "SEUS PRESETS"),
    "pre.save_current": ("SAVE CURRENT STATE AS PRESET", "SALVAR ESTADO ATUAL COMO PRESET"),
    "pre.name_q": ("Preset name", "Nome do preset"),
    "pre.stock": ("STOCK", "STOCK"),
    "pre.stock_d": ("Reverts every tweak VOLT applied and resets GPU power limit and clocks. Use it before a benchmark baseline.",
                    "Reverte todos os tweaks que o VOLT aplicou e reseta limite de potência e clocks da GPU. Use antes de um baseline de benchmark."),
    "pre.safe": ("SAFE", "SEGURO"),
    "pre.safe_d": ("Only MEASURED tweaks with zero downside: power plan, Game DVR off, mouse acceleration off, USB suspend off, PCIe power off, timer resolution.",
                   "Só tweaks MEDIDOS sem contrapartida: plano de energia, Game DVR off, aceleração do mouse off, suspensão USB off, energia PCIe off, resolução de timer."),
    "pre.comp": ("COMPETITIVE", "COMPETITIVO"),
    "pre.comp_d": ("SAFE plus CPU min state, fullscreen optimizations off, multimedia scheduler, Nagle off, Windows 11 global timer, GPU power limit max and locked clocks.",
                   "SEGURO mais estado mínimo da CPU, otimizações de tela cheia off, agendador multimídia, Nagle off, timer global do Windows 11, limite de potência da GPU no máximo e clocks travados."),
    "pre.max": ("MAX", "MAX"),
    "pre.max_d": ("Everything, including the mixed and placebo-level tweaks (HAGS on, Game Mode on, visual effects off, TCP tuning). Benchmark against COMPETITIVE; keep whichever wins.",
                  "Tudo, incluindo os tweaks de nível misto e placebo (HAGS on, Modo Jogo on, efeitos visuais off, ajuste TCP). Compare com COMPETITIVO no benchmark; fique com o que vencer."),
    "pre.applying": ("Applying %s...", "Aplicando %s..."),
    "pre.applied": ("%s applied. %d tweaks on, %d reverted.", "%s aplicado. %d tweaks ligados, %d revertidos."),
    "pre.tweaks": ("%d tweaks", "%d tweaks"),
    "pre.gpu_pl": ("GPU power limit %s", "Limite de potência GPU %s"),
    "pre.gpu_lock": ("clocks locked", "clocks travados"),
    "pre.ab": ("Afterburner profile %d", "Perfil Afterburner %d"),
    "pre.reboot_note": ("Some tweaks in this mode need a reboot (marked REBOOT in TWEAKS).",
                        "Alguns tweaks deste modo precisam reiniciar (marcados REINICIAR em TWEAKS)."),

    # export page
    "exp.title": ("EXPORT", "EXPORTAR"),
    "exp.sub": ("Files go to volt_data/exports unless you pick a folder.", "Os arquivos vão para volt_data/exports a menos que você escolha uma pasta."),
    "exp.json": ("FULL JSON", "JSON COMPLETO"),
    "exp.json_d": ("Hardware, tweak state, backups, every run with raw frametimes and sensor samples, recommendations.",
                   "Hardware, estado dos tweaks, backups, todas as rodadas com frametimes brutos e amostras de sensor, recomendações."),
    "exp.csv": ("RUNS CSV", "CSV DAS RODADAS"),
    "exp.csv_d": ("One row per run with all metrics, plus one frametime CSV per game run.",
                  "Uma linha por rodada com todas as métricas, mais um CSV de frametimes por rodada de jogo."),
    "exp.html": ("HTML REPORT", "RELATÓRIO HTML"),
    "exp.html_d": ("Self-contained dark report with system summary, run table, frametime chart of the latest run and recommendations. Opens in any browser.",
                   "Relatório escuro autocontido com resumo do sistema, tabela de rodadas, gráfico de frametime da última rodada e recomendações. Abre em qualquer navegador."),
    "exp.summary": ("TEXT SUMMARY", "RESUMO EM TEXTO"),
    "exp.summary_d": ("Short block for Discord or a forum post.", "Bloco curto para Discord ou fórum."),
    "exp.choose": ("CHOOSE FOLDER", "ESCOLHER PASTA"),
    "exp.open": ("OPEN FOLDER", "ABRIR PASTA"),
    "exp.written": ("Written: %s", "Gravado: %s"),
    "exp.folder": ("FOLDER", "PASTA"),
    "exp.export": ("EXPORT", "EXPORTAR"),

    # settings page
    "set.title": ("SETTINGS", "AJUSTES"),
    "set.lang": ("LANGUAGE", "IDIOMA"),
    "set.pm": ("PresentMon path", "Caminho do PresentMon"),
    "set.ab": ("MSI Afterburner path", "Caminho do MSI Afterburner"),
    "set.xtu": ("Intel XTU path", "Caminho do Intel XTU"),
    "set.browse": ("BROWSE", "PROCURAR"),
    "set.data": ("DATA FOLDER", "PASTA DE DADOS"),
    "set.about": ("ABOUT", "SOBRE"),
    "set.about_t": ("VOLT %s. Local only, no accounts, no telemetry, no kernel driver. Tweaks: Windows registry, powercfg, netsh, ntdll timer. GPU: nvidia-smi and MSI Afterburner profiles. Benchmarks: built-in synthetic tests and Intel PresentMon.",
                    "VOLT %s. Só local, sem contas, sem telemetria, sem driver de kernel. Tweaks: registro do Windows, powercfg, netsh, timer do ntdll. GPU: nvidia-smi e perfis do MSI Afterburner. Benchmarks: testes sintéticos internos e Intel PresentMon."),
    "set.danger": ("DANGER ZONE", "ZONA DE PERIGO"),
    "set.wipe": ("DELETE ALL RUNS", "APAGAR TODAS AS RODADAS"),
    "set.wipe_q": ("Delete every saved benchmark run?", "Apagar todas as rodadas de benchmark salvas?"),
    "set.monitor": ("MONITOR INTERVAL (s)", "INTERVALO DO MONITOR (s)"),
    "set.log": ("OPEN LOG", "ABRIR LOG"),
}


# ---- v2 keys: new tweaks, stress engine, cleaner, full scan and fix list ---------------------
T.update({
    "tw.cat.system": ("SYSTEM", "SISTEMA"),
    "tweak.power_mode.n": ("Windows power mode: Best performance", "Modo de energia do Windows: Melhor desempenho"),
    "tweak.power_mode.w": ("Sets the power mode slider (Settings > System > Power & battery) to Best performance. On laptops the firmware reads it to decide CPU power limits and fan behavior.",
                           "Coloca o seletor de modo de energia (Configurações > Sistema > Energia e bateria) em Melhor desempenho. Em notebooks o firmware usa isso para decidir limites de potência da CPU e o comportamento dos fans."),
    "tweak.power_mode.r": ("More heat and fan noise. Only works while the Balanced plan is active.",
                           "Mais calor e ruído de fan. Só funciona com o plano Equilibrado ativo."),
    "tweak.windowed_opt.n": ("Optimizations for windowed games", "Otimizações para jogos em janela"),
    "tweak.windowed_opt.w": ("DX10/11 games in borderless or windowed mode switch to the flip presentation model: lower latency, and Auto HDR / VRR work in windowed mode.",
                             "Jogos DX10/11 em modo sem borda ou janela passam para o modelo de apresentação flip: menos latência, e Auto HDR / VRR funcionam em janela."),
    "tweak.windowed_opt.r": ("Rare overlay or capture glitches in old games. Reversible.", "Raros problemas de overlay ou captura em jogos antigos. Reversível."),
    "tweak.hibernate_off.n": ("Hibernation off (deletes hiberfil.sys)", "Hibernação off (apaga o hiberfil.sys)"),
    "tweak.hibernate_off.w": ("powercfg /hibernate off. Frees the hibernation file (often 40% of the RAM size) and disables Fast Startup, so every boot is a clean boot.",
                              "powercfg /hibernate off. Libera o arquivo de hibernação (costuma ter 40% do tamanho da RAM) e desliga a Inicialização Rápida, então todo boot é limpo."),
    "tweak.hibernate_off.r": ("No Hibernate option in the power menu and boots take a few seconds longer. On a laptop a dead battery loses open work.",
                              "Sem a opção Hibernar no menu de energia e o boot leva alguns segundos a mais. Num notebook, bateria acabando perde o trabalho aberto."),
    "tweak.hvci_off.n": ("Memory integrity (VBS) off", "Integridade de memória (VBS) off"),
    "tweak.hvci_off.w": ("Turns off Core isolation > Memory integrity. It checks every kernel driver inside a hypervisor, which costs a few percent in some games.",
                         "Desliga Isolamento de núcleo > Integridade de memória. Ele verifica todo driver de kernel dentro de um hipervisor, o que custa alguns por cento em alguns jogos."),
    "tweak.hvci_off.r": ("Real security trade-off: malicious drivers get easier. Some anti-cheats and work policies require it on. Needs a reboot.",
                         "Troca real de segurança: drivers maliciosos ficam mais fáceis. Alguns anti-cheats e políticas de trabalho exigem ligado. Precisa reiniciar."),

    "st.idle": ("Reading the idle baseline...", "Lendo a base em idle..."),
    "st.starting": ("Starting the load...", "Iniciando a carga..."),
    "st.gpu_died": ("GPU stress stopped: %s", "Stress de GPU parou: %s"),

    "cl.group.windows": ("WINDOWS", "WINDOWS"),
    "cl.group.browsers": ("BROWSERS", "NAVEGADORES"),
    "cl.group.apps": ("APPS", "APPS"),
    "cl.group.gpu": ("GPU & GAME CACHES", "CACHES DE GPU E JOGOS"),
    "cl.group.dev": ("DEVELOPER", "DESENVOLVEDOR"),
    "cl.item.user_temp": ("User temp files", "Temporários do usuário"),
    "cl.desc.user_temp": ("Your Temp folder, files older than 24 h (installers in progress are left alone).",
                          "Sua pasta Temp, arquivos com mais de 24 h (instaladores em andamento ficam)."),
    "cl.item.win_temp": ("Windows temp files", "Temporários do Windows"),
    "cl.desc.win_temp": ("Windows\\Temp, files older than 24 h.", "Windows\\Temp, arquivos com mais de 24 h."),
    "cl.item.wu_cache": ("Windows Update downloads", "Downloads do Windows Update"),
    "cl.desc.wu_cache": ("Installer files of updates already applied. Anything still pending is downloaded again if needed.",
                         "Instaladores de atualizações já aplicadas. O que ainda estiver pendente é baixado de novo se precisar."),
    "cl.item.do_cache": ("Delivery Optimization cache", "Cache da Otimização de Entrega"),
    "cl.desc.do_cache": ("Update pieces Windows keeps to share with other PCs.", "Pedaços de atualização que o Windows guarda para compartilhar com outros PCs."),
    "cl.item.wer": ("Error reports", "Relatórios de erro"),
    "cl.desc.wer": ("Windows Error Reporting archive and queue.", "Arquivo e fila do Relatório de Erros do Windows."),
    "cl.item.dumps": ("Crash dumps", "Dumps de crash"),
    "cl.desc.dumps": ("Minidumps, MEMORY.DMP and app crash dumps. Keep them if you are chasing a blue screen.",
                      "Minidumps, MEMORY.DMP e dumps de apps. Guarde se estiver investigando uma tela azul."),
    "cl.item.thumbs": ("Thumbnail cache", "Cache de miniaturas"),
    "cl.desc.thumbs": ("Rebuilt by Explorer. Most files are locked while Explorer runs.", "Recriado pelo Explorer. A maioria fica travada enquanto o Explorer roda."),
    "cl.item.win_logs": ("Windows log files", "Logs do Windows"),
    "cl.desc.win_logs": ("Setup and servicing logs older than 7 days.", "Logs de instalação e manutenção com mais de 7 dias."),
    "cl.item.recycle": ("Recycle Bin", "Lixeira"),
    "cl.desc.recycle": ("Everything in the Recycle Bin of every drive.", "Tudo na Lixeira de todos os discos."),
    "cl.item.chrome": ("Chrome cache", "Cache do Chrome"),
    "cl.item.edge": ("Edge cache", "Cache do Edge"),
    "cl.item.brave": ("Brave cache", "Cache do Brave"),
    "cl.item.opera": ("Opera / Opera GX cache", "Cache do Opera / Opera GX"),
    "cl.item.firefox": ("Firefox cache", "Cache do Firefox"),
    "cl.desc.browser": ("Page, code, GPU and shader caches of every profile. Logins, history and bookmarks stay.",
                        "Caches de página, código, GPU e shader de todos os perfis. Logins, histórico e favoritos ficam."),
    "cl.item.cookies": ("Browser cookies", "Cookies dos navegadores"),
    "cl.desc.cookies": ("Signs you out of every site. Only runs with the browsers closed.",
                        "Desloga você de todos os sites. Só roda com os navegadores fechados."),
    "cl.item.history": ("Browser history", "Histórico dos navegadores"),
    "cl.desc.history": ("Chromium browsers only (Firefox keeps bookmarks in the same file, so it is left alone). Browsers must be closed.",
                        "Só navegadores Chromium (o Firefox guarda favoritos no mesmo arquivo, então fica). Navegadores precisam estar fechados."),
    "cl.item.discord": ("Discord cache", "Cache do Discord"),
    "cl.desc.discord": ("Media, code and GPU cache.", "Cache de mídia, código e GPU."),
    "cl.item.steam": ("Steam web cache and logs", "Cache web e logs do Steam"),
    "cl.desc.steam": ("Store and overlay browser cache, logs and dumps. Games are not touched.",
                      "Cache do navegador da loja e overlay, logs e dumps. Jogos não são tocados."),
    "cl.item.epic": ("Epic Games Launcher cache", "Cache do Epic Games Launcher"),
    "cl.desc.epic": ("Web cache and logs.", "Cache web e logs."),
    "cl.item.spotify": ("Spotify cache", "Cache do Spotify"),
    "cl.desc.spotify": ("Streamed-music cache (Data folder). Close Spotify for a full clean.",
                        "Cache de músicas tocadas (pasta Data). Feche o Spotify para limpar tudo."),
    "cl.item.vscode": ("VS Code cache and logs", "Cache e logs do VS Code"),
    "cl.desc.vscode": ("Editor caches and logs. Settings and extensions stay.", "Caches e logs do editor. Configurações e extensões ficam."),
    "cl.item.nv_installer": ("NVIDIA installer leftovers", "Sobras de instalador NVIDIA"),
    "cl.desc.nv_installer": ("Extracted driver packages in C:\\NVIDIA and the NVIDIA downloader cache.",
                             "Pacotes de driver extraídos em C:\\NVIDIA e o cache do downloader da NVIDIA."),
    "cl.item.dx_cache": ("DirectX shader cache", "Cache de shader do DirectX"),
    "cl.item.nv_cache": ("NVIDIA shader cache", "Cache de shader da NVIDIA"),
    "cl.item.steam_shader": ("Steam shader pre-caches", "Pré-caches de shader do Steam"),
    "cl.desc.rebuild": ("Rebuilt automatically: the first launch of each game stutters while it rebuilds. Worth clearing after a driver update if games stutter.",
                        "Recriado sozinho: a primeira abertura de cada jogo engasga enquanto recria. Vale limpar depois de atualizar o driver se os jogos engasgarem."),
    "cl.item.pip": ("pip cache", "Cache do pip"),
    "cl.desc.pip": ("Downloaded Python wheels.", "Wheels de Python baixados."),
    "cl.item.conda": ("Conda package archives", "Arquivos de pacotes do Conda"),
    "cl.desc.conda": ("Downloaded .tar.bz2 / .conda archives in anaconda3\\pkgs (same as conda clean --tarballs). Installed packages stay.",
                      "Arquivos .tar.bz2 / .conda baixados em anaconda3\\pkgs (igual ao conda clean --tarballs). Pacotes instalados ficam."),
    "cl.item.npm": ("npm cache", "Cache do npm"),
    "cl.desc.npm": ("Downloaded npm packages.", "Pacotes npm baixados."),

    "scan.step.hw": ("Hardware", "Hardware"),
    "scan.step.power": ("Power & display", "Energia & monitor"),
    "scan.step.security": ("Security", "Segurança"),
    "scan.step.latency": ("Latency", "Latência"),
    "scan.step.background": ("Background load", "Carga em segundo plano"),
    "scan.step.startup": ("Startup & programs", "Inicialização & programas"),
    "scan.step.storage": ("Storage", "Armazenamento"),
    "scan.step.games": ("Games", "Jogos"),
    "scan.step.network": ("Network", "Rede"),
    "scan.step.junk": ("Junk files", "Arquivos inúteis"),
    "scan.step.bench": ("Benchmark", "Benchmark"),
    "scan.step.stress": ("Stress test", "Teste de stress"),
    "fx.cat.setup": ("SETUP", "CONFIGURAÇÃO"),
    "fx.cat.thermal": ("THERMALS", "TEMPERATURA"),
    "fx.cat.background": ("BACKGROUND", "SEGUNDO PLANO"),
    "fx.cat.storage": ("STORAGE", "ARMAZENAMENTO"),
    "fx.cat.network": ("NETWORK", "REDE"),
    "fx.cat.latency": ("LATENCY", "LATÊNCIA"),
    "fx.rp": ("Creating a System Restore point...", "Criando um ponto de restauração do sistema..."),
    "sc.v1": ("Held back: several things are costing you performance.", "Travado: várias coisas estão custando desempenho."),
    "sc.v2": ("Needs work: fixable problems found.", "Precisa de ajuste: problemas corrigíveis encontrados."),
    "sc.v3": ("Good: a few fixes left.", "Bom: faltam poucos ajustes."),
    "sc.v4": ("Tuned: nothing important left.", "Afinado: nada importante sobrando."),
    "at.testing": ("Auto-tune: measuring %s...", "Auto-tune: medindo %s..."),
    "at.cfg.current": ("current setup", "configuração atual"),
    "at.cfg.mode": ("Balanced plan + Best performance mode", "plano Equilibrado + modo Melhor desempenho"),
    "at.cfg.plan": ("High / Ultimate performance plan", "plano Alto / Desempenho máximo"),

    "fx.refresh.t": ("Display below its maximum refresh rate", "Monitor abaixo da taxa máxima"),
    "fx.refresh.y": ("%s is running at %d Hz, but supports %d Hz at this resolution.", "%s está em %d Hz, mas suporta %d Hz nessa resolução."),
    "fx.refresh.h": ("One click sets the highest rate the driver offers at the current resolution. Undo restores the old rate.",
                     "Um clique aplica a maior taxa que o driver oferece na resolução atual. Desfazer volta a taxa antiga."),
    "fx.refresh.g": ("smoother motion, lower input latency", "movimento mais fluido, menos latência de input"),
    "fx.battery.t": ("Running on battery", "Rodando na bateria"),
    "fx.battery.y": ("The laptop is on battery (%d%%). Windows and the firmware cut CPU and GPU power hard on battery.",
                     "O notebook está na bateria (%d%%). O Windows e o firmware cortam muito a potência de CPU e GPU na bateria."),
    "fx.battery.h": ("Plug the charger in before gaming or testing. Every measurement taken on battery is misleading.",
                     "Ligue o carregador antes de jogar ou testar. Toda medição feita na bateria engana."),
    "fx.battery.g": ("the full CPU and GPU power budget", "o orçamento total de potência de CPU e GPU"),
    "fx.power_mode.t": ("Windows power mode is not on Best performance", "Modo de energia do Windows não está em Melhor desempenho"),
    "fx.power_mode.y": ("On laptops the power mode is one of the inputs the firmware uses to set CPU power limits and fan behavior.",
                        "Em notebooks o modo de energia é uma das entradas que o firmware usa para definir limites de potência da CPU e o comportamento dos fans."),
    "fx.power_mode.h": ("One click sets Best performance (Settings > System > Power & battery > Power mode). Works on the Balanced plan.",
                        "Um clique aplica Melhor desempenho (Configurações > Sistema > Energia e bateria > Modo de energia). Funciona no plano Equilibrado."),
    "fx.power_mode.g": ("higher sustained CPU clocks", "clocks de CPU sustentados maiores"),
    "fx.oem.t": ("Laptop: pick the OEM performance mode", "Notebook: escolha o modo performance do fabricante"),
    "fx.oem.y": ("Fan curve, GPU power target and GPU mode (hybrid or discrete) are set in %s, not in Windows. VOLT cannot read that state, so check it.",
                 "Curva de fan, alvo de potência da GPU e modo da GPU (híbrido ou dedicado) ficam no %s, não no Windows. O VOLT não consegue ler esse estado, então confira."),
    "fx.oem.h": ("OPEN starts it. Choose Performance mode, fans on max or aggressive auto, and if there is a GPU mode switch pick Discrete (needs a reboot). Then run STRESS again to see the difference.",
                 "ABRIR inicia o app. Escolha modo Performance, fans no máximo ou automático agressivo, e se houver seletor de modo da GPU escolha Dedicada (precisa reiniciar). Depois rode o STRESS de novo para ver a diferença."),
    "fx.oem.g": ("the biggest single lever on a gaming laptop", "a maior alavanca individual num notebook gamer"),
    "fx.oem_na.t": ("Laptop: pick the OEM performance mode", "Notebook: escolha o modo performance do fabricante"),
    "fx.oem_na.y": ("Fan curve, GPU power target and GPU mode (hybrid or discrete) are set in the manufacturer's app (OMEN Gaming Hub, Lenovo Vantage, Armoury Crate, MSI Center), not in Windows. None was found in the Start menu.",
                    "Curva de fan, alvo de potência da GPU e modo da GPU (híbrido ou dedicado) ficam no app do fabricante (OMEN Gaming Hub, Lenovo Vantage, Armoury Crate, MSI Center), não no Windows. Nenhum foi encontrado no menu Iniciar."),
    "fx.oem_na.h": ("Install your laptop's control app from the Microsoft Store or the manufacturer's site, then choose Performance mode and max fans, and Discrete GPU mode if offered.",
                    "Instale o app de controle do seu notebook pela Microsoft Store ou pelo site do fabricante, depois escolha modo Performance e fans no máximo, e modo de GPU Dedicada se houver."),
    "fx.oem_na.g": ("the biggest single lever on a gaming laptop", "a maior alavanca individual num notebook gamer"),
    "fx.power_plan.t": ("Power plan is not High / Ultimate performance", "Plano de energia não está em Alto / Desempenho máximo"),
    "fx.power_plan.y": ("Active plan: %s. Balanced lets cores park and clock down between frames.",
                        "Plano ativo: %s. O Equilibrado deixa núcleos estacionarem e baixarem clock entre frames."),
    "fx.power_plan.h": ("One click switches to Ultimate Performance (High performance if unavailable). Undo returns to your plan.",
                        "Um clique muda para Desempenho máximo (Alto desempenho se não existir). Desfazer volta ao seu plano."),
    "fx.power_plan.g": ("steadier frametimes, small FPS gain", "frametime mais estável, ganho pequeno de FPS"),
    "fx.timer.t": ("Timer resolution not pinned", "Resolução de timer não fixada"),
    "fx.timer.y": ("Current resolution %.2f ms: a 1 ms sleep takes up to %.1f ms (p99). Frame limiters and game loops that sleep wake up late.",
                   "Resolução atual %.2f ms: um sleep de 1 ms leva até %.1f ms (p99). Limitadores de frame e loops de jogo que dormem acordam atrasados."),
    "fx.timer.h": ("Applies the 0.5 ms timer (active while VOLT is open) and, on Windows 11, the global timer flag so it reaches the game too (reboot).",
                   "Aplica o timer de 0,5 ms (ativo enquanto o VOLT está aberto) e, no Windows 11, a flag de timer global para valer no jogo também (reiniciar)."),
    "fx.timer.g": ("more precise frame pacing", "frame pacing mais preciso"),
    "fx.game_dvr.t": ("Game Bar background recording is on", "Gravação em segundo plano da Game Bar ligada"),
    "fx.game_dvr.y": ("Game DVR keeps a capture hook and a recording buffer attached to every game.",
                      "O Game DVR mantém um hook de captura e um buffer de gravação em todo jogo."),
    "fx.game_dvr.h": ("One click turns off Game DVR and background recording. You lose Win+G capture and instant replay.",
                      "Um clique desliga o Game DVR e a gravação em segundo plano. Você perde a captura Win+G e o replay instantâneo."),
    "fx.game_dvr.g": ("fewer frametime spikes", "menos picos de frametime"),
    "fx.safe_rest.t": ("Remaining SAFE tweaks", "Tweaks SEGUROS restantes"),
    "fx.safe_rest.y": ("Not applied yet: %s.", "Ainda não aplicados: %s."),
    "fx.safe_rest.h": ("Low-risk, reversible settings from the SAFE preset. Details in TWEAKS.",
                       "Ajustes de baixo risco e reversíveis do preset SEGURO. Detalhes em TWEAKS."),
    "fx.safe_rest.g": ("small, adds up", "pequeno, soma"),
    "fx.windowed.t": ("Optimizations for windowed games are off", "Otimizações para jogos em janela desligadas"),
    "fx.windowed.y": ("DX10/11 games in borderless or windowed mode keep the old presentation model, which adds latency.",
                      "Jogos DX10/11 em modo sem borda ou janela ficam no modelo de apresentação antigo, que adiciona latência."),
    "fx.windowed.h": ("One click turns on the Windows 11 flip-model upgrade for windowed games (Settings > Display > Graphics). It also lets Auto HDR and VRR work in windowed mode.",
                      "Um clique liga o upgrade para modelo flip do Windows 11 em jogos em janela (Configurações > Tela > Gráficos). Também libera Auto HDR e VRR em janela."),
    "fx.windowed.g": ("lower latency in borderless mode", "menos latência em modo sem borda"),
    "fx.gpu_pref.t": ("Games not pinned to the dedicated GPU", "Jogos não fixados na GPU dedicada"),
    "fx.gpu_pref.y": ("This PC has an integrated and a dedicated GPU. %d game(s) are on 'Let Windows decide': %s.",
                      "Este PC tem GPU integrada e dedicada. %d jogo(s) estão em 'Deixar o Windows decidir': %s."),
    "fx.gpu_pref.h": ("One click sets each game to High performance in Windows graphics settings, so it can never start on the integrated GPU. Undo restores the previous setting.",
                      "Um clique coloca cada jogo em Alto desempenho nas configurações de gráficos do Windows, então ele nunca abre na GPU integrada. Desfazer volta o ajuste anterior."),
    "fx.gpu_pref.g": ("no accidental iGPU launches", "nenhum jogo abrindo na iGPU por engano"),
    "fx.hags.t": ("Hardware-accelerated GPU scheduling is off", "Agendamento de GPU acelerado por hardware desligado"),
    "fx.hags.y": ("Your RTX card supports DLSS Frame Generation, which requires HAGS.", "Sua RTX suporta DLSS Frame Generation, que exige o HAGS."),
    "fx.hags.h": ("Turns HAGS on (reboot). Results vary by game and driver, so benchmark with and without it.",
                  "Liga o HAGS (reiniciar). O resultado varia por jogo e driver, então faça benchmark com e sem."),
    "fx.hags.g": ("unlocks Frame Generation", "libera o Frame Generation"),
    "fx.driver.t": ("NVIDIA driver is old", "Driver NVIDIA desatualizado"),
    "fx.driver.y": ("Installed driver dates from %s (%d days ago). New games get fixes and performance profiles in newer drivers.",
                    "O driver instalado é de %s (%d dias atrás). Jogos novos recebem correções e perfis de desempenho em drivers mais novos."),
    "fx.driver.h": ("OPEN starts the NVIDIA app (or the download page). Pick the Game Ready driver.",
                    "ABRIR inicia o NVIDIA app (ou a página de download). Escolha o driver Game Ready."),
    "fx.driver.g": ("game fixes, sometimes FPS", "correções de jogos, às vezes FPS"),
    "fx.reboot.t": ("A restart is pending", "Reinicialização pendente"),
    "fx.reboot.y": ("Windows is waiting for a restart (%s). Half-installed updates keep services busy in the background.",
                    "O Windows está esperando reiniciar (%s). Atualizações pela metade mantêm serviços ocupados em segundo plano."),
    "fx.reboot.h": ("Restart (not Shut down) when convenient.", "Reinicie (não Desligue) quando puder."),
    "fx.reboot.g": ("clean background", "segundo plano limpo"),
    "fx.uptime.t": ("Long time without a restart", "Muito tempo sem reiniciar"),
    "fx.uptime.y": ("Last restart %.0f days ago. With Fast Startup on, Shut down does not reset the kernel; only Restart does.",
                    "Último reinício há %.0f dias. Com a Inicialização Rápida ligada, Desligar não reinicia o kernel; só Reiniciar."),
    "fx.uptime.h": ("Use Restart before long sessions and before benchmarks.", "Use Reiniciar antes de sessões longas e de benchmarks."),
    "fx.uptime.g": ("stable baseline", "base estável"),
    "fx.hvci.t": ("Memory integrity (VBS) is on", "Integridade de memória (VBS) ligada"),
    "fx.hvci.y": ("Core isolation > Memory integrity is running. It protects the kernel against malicious drivers and costs a few percent in some games, often nothing.",
                  "Isolamento de núcleo > Integridade de memória está ativo. Protege o kernel contra drivers maliciosos e custa alguns por cento em alguns jogos, muitas vezes nada."),
    "fx.hvci.h": ("Optional, and a real security trade-off. Turning it off needs a reboot. Some anti-cheats and work policies require it; if a game refuses to start, turn it back on.",
                  "Opcional, e uma troca real de segurança. Desligar precisa reiniciar. Alguns anti-cheats e políticas de trabalho exigem; se um jogo não abrir, ligue de novo."),
    "fx.hvci.g": ("a few percent in some games", "alguns por cento em alguns jogos"),
    "fx.autotune.t": ("Let VOLT measure the best power setup", "Deixe o VOLT medir a melhor configuração de energia"),
    "fx.autotune.y": ("Auto-tune has never run on this PC.", "O auto-tune nunca rodou neste PC."),
    "fx.autotune.h": ("About 2 minutes at 100% CPU. It measures your current power setup, the Best performance mode and the High performance plan under a real all-core load, then keeps the winner if it is at least 3% faster.",
                      "Uns 2 minutos com a CPU em 100%. Mede sua configuração atual, o modo Melhor desempenho e o plano Alto desempenho sob carga real em todos os núcleos, e fica com o vencedor se for pelo menos 3% mais rápido."),
    "fx.autotune.g": ("the setup that is actually fastest here", "a configuração que é de fato a mais rápida aqui"),
    "fx.no_stress.t": ("Thermals never tested", "Temperatura nunca testada"),
    "fx.no_stress.y": ("No stress test on record, so throttling and stability are unknown.",
                       "Nenhum teste de stress registrado: throttling e estabilidade são desconhecidos."),
    "fx.no_stress.h": ("STRESS runs CPU, RAM and GPU at 100% and watches clocks, limits and computation errors. 3 minutes of CPU+GPU is enough for a first read.",
                       "O STRESS roda CPU, RAM e GPU a 100% e observa clocks, limites e erros de cálculo. 3 minutos de CPU+GPU bastam para uma primeira leitura."),
    "fx.no_stress.g": ("find out if heat is eating your FPS", "descobrir se o calor está comendo seu FPS"),
    "fx.unstable.t": ("Computation errors under load", "Erros de cálculo sob carga"),
    "fx.unstable.y": ("The last stress test found %d CPU, %d RAM and %d GPU errors. A healthy PC finds zero.",
                      "O último teste de stress achou %d erros de CPU, %d de RAM e %d de GPU. Um PC saudável acha zero."),
    "fx.unstable.h": ("Remove any overclock or undervolt (XTU, BIOS, Afterburner), load default BIOS settings and test again. If RAM errors persist, run Windows Memory Diagnostic (mdsched.exe).",
                      "Remova qualquer overclock ou undervolt (XTU, BIOS, Afterburner), carregue os padrões da BIOS e teste de novo. Se os erros de RAM continuarem, rode o Diagnóstico de Memória do Windows (mdsched.exe)."),
    "fx.unstable.g": ("no random crashes", "sem crashes aleatórios"),
    "fx.cpu_throttle.t": ("CPU clock drops under sustained load", "Clock da CPU cai sob carga sustentada"),
    "fx.cpu_throttle.y": ("Effective clock fell %.0f%% during the stress test (%d MHz at the start, %d MHz at the end).",
                          "O clock efetivo caiu %.0f%% no teste de stress (%d MHz no início, %d MHz no fim)."),
    "fx.cpu_throttle.h": ("Part of the drop can be the turbo time window ending, which is by design. A big drop with high temperatures is cooling: check the cooler mount and fan curve, then undervolt (CPU & RAM tab).",
                          "Parte da queda pode ser o fim da janela de turbo, que é de projeto. Queda grande com temperatura alta é refrigeração: confira a montagem do cooler e a curva de fan, depois faça undervolt (aba CPU & RAM)."),
    "fx.cpu_throttle.g": ("higher sustained clocks, better 1% lows", "clocks sustentados maiores, 1% lows melhores"),
    "fx.cpu_throttle_l.t": ("CPU clock drops under sustained load", "Clock da CPU cai sob carga sustentada"),
    "fx.cpu_throttle_l.y": ("Effective clock fell %.0f%% during the stress test (%d MHz at the start, %d MHz at the end).",
                            "O clock efetivo caiu %.0f%% no teste de stress (%d MHz no início, %d MHz no fim)."),
    "fx.cpu_throttle_l.h": ("On a laptop cooling is the real limit: OEM Performance mode with max fans, a cooling pad or a raised rear, clean vents. Try an undervolt in XTU (often locked on OEM BIOSes). Capping FPS in CPU-bound games leaves more of the shared cooling to the CPU.",
                            "Num notebook a refrigeração é o limite real: modo Performance do fabricante com fans no máximo, base refrigerada ou traseira elevada, entradas de ar limpas. Tente undervolt no XTU (costuma ser travado em BIOS de fabricante). Limitar o FPS em jogos limitados por CPU deixa mais da refrigeração compartilhada para a CPU."),
    "fx.cpu_throttle_l.g": ("higher sustained clocks", "clocks sustentados maiores"),
    "fx.tz_hot.t": ("Thermal zone above 95 C", "Zona térmica acima de 95 C"),
    "fx.tz_hot.y": ("The hottest ACPI thermal zone reached %.0f C under load.", "A zona térmica ACPI mais quente chegou a %.0f C sob carga."),
    "fx.tz_hot.h": ("Fix cooling before any tuning. Desktop: reseat the cooler, check pump and fans. Laptop: clean the vents and raise the rear.",
                    "Resolva a refrigeração antes de qualquer ajuste. Desktop: remonte o cooler, confira bomba e fans. Notebook: limpe as entradas de ar e eleve a traseira."),
    "fx.tz_hot.g": ("headroom for boost", "folga para o boost"),
    "fx.gpu_igpu.t": ("The GPU test ran on the integrated GPU", "O teste de GPU rodou na GPU integrada"),
    "fx.gpu_igpu.y": ("Renderer reported: %s. Anything not pinned to the dedicated GPU can land on the weak one.",
                      "Renderer informado: %s. Qualquer coisa não fixada na GPU dedicada pode cair na fraca."),
    "fx.gpu_igpu.h": ("Pin your games to High performance (the GPU fix in this list does it in one click). If the laptop has a MUX switch, Discrete mode in the OEM app removes the problem entirely.",
                      "Fixe seus jogos em Alto desempenho (o ajuste de GPU desta lista faz em um clique). Se o notebook tem chave MUX, o modo Dedicado no app do fabricante elimina o problema."),
    "fx.gpu_igpu.g": ("games on the right GPU", "jogos na GPU certa"),
    "fx.gpu_thermal.t": ("GPU slows down from heat", "GPU reduz clock por calor"),
    "fx.gpu_thermal.y": ("Thermal or hardware slowdown was active in %d%% of the stress samples, peak %.0f C.",
                         "Redução térmica ou por hardware ativa em %d%% das amostras, pico de %.0f C."),
    "fx.gpu_thermal.h": ("More aggressive fan curve (Afterburner or the OEM app), better airflow or a cooling pad, clean dust. An undervolt curve in Afterburner cuts heat at the same clock.",
                         "Curva de fan mais agressiva (Afterburner ou app do fabricante), melhor fluxo de ar ou base refrigerada, limpar a poeira. Uma curva de undervolt no Afterburner reduz o calor no mesmo clock."),
    "fx.gpu_thermal.g": ("stable boost clocks", "boost estável"),
    "fx.fps_cap.t": ("Cap FPS in CPU-bound games", "Limite o FPS em jogos limitados por CPU"),
    "fx.fps_cap.y": ("With CPU and GPU loaded together the CPU clock dropped. In a laptop both share the same heat pipes.",
                     "Com CPU e GPU carregadas juntas o clock da CPU caiu. Num notebook as duas dividem os mesmos heat pipes."),
    "fx.fps_cap.h": ("In CS2 and similar games set fps_max near what you actually hold, or use NVIDIA Reflex or a driver cap. Less GPU heat leaves more cooling to the CPU, which is what limits those games.",
                     "No CS2 e jogos parecidos coloque fps_max perto do que você realmente segura, ou use NVIDIA Reflex ou um limite no driver. Menos calor na GPU deixa mais refrigeração para a CPU, que é o que limita esses jogos."),
    "fx.fps_cap.g": ("steadier 1% lows", "1% lows mais estáveis"),
    "fx.startup.t": ("Startup apps you probably do not need", "Apps de inicialização que você provavelmente não precisa"),
    "fx.startup.y": ("%d apps flagged to disable: %s.", "%d apps marcados para desativar: %s."),
    "fx.startup.h": ("One click disables them at logon exactly like Task Manager does (the programs stay installed). Undo turns them back on. The full list is in CLEANER > STARTUP.",
                     "Um clique desativa na inicialização exatamente como o Gerenciador de Tarefas (os programas continuam instalados). Desfazer liga de novo. A lista completa está em LIMPEZA > INICIALIZAÇÃO."),
    "fx.startup.g": ("faster boot, less background load", "boot mais rápido, menos carga em segundo plano"),
    "fx.services.t": ("Telemetry and unused services running", "Telemetria e serviços sem uso rodando"),
    "fx.services.y": ("Can be turned off with no loss: %s.", "Podem ser desligados sem perda: %s."),
    "fx.services.h": ("One click sets them to Disabled or Manual and stops them. Undo restores the original start type and starts them again.",
                      "Um clique coloca em Desativado ou Manual e para os serviços. Desfazer volta o tipo de inicialização original e inicia de novo."),
    "fx.services.g": ("less background CPU and disk", "menos CPU e disco em segundo plano"),
    "fx.services_opt.t": ("Optional: SysMain and Windows Search", "Opcional: SysMain e Windows Search"),
    "fx.services_opt.y": ("Running: %s. On a fast NVMe they add background disk and CPU activity for little gain.",
                          "Rodando: %s. Num NVMe rápido eles adicionam atividade de disco e CPU em segundo plano com pouco ganho."),
    "fx.services_opt.h": ("Sets them to Manual. Trade-off: Start menu and file search index more slowly. Reversible.",
                          "Coloca em Manual. Contrapartida: a busca do menu Iniciar e de arquivos indexa mais devagar. Reversível."),
    "fx.services_opt.g": ("situational", "situacional"),
    "fx.bg_cpu.t": ("Background CPU load at idle", "Carga de CPU em segundo plano no idle"),
    "fx.bg_cpu.y": ("%.0f%% CPU with nothing open. Top: %s.", "%.0f%% de CPU sem nada aberto. Maiores: %s."),
    "fx.bg_cpu.h": ("TWEAKS > BACKGROUND PROCESSES shows the live list. Close or uninstall what you do not recognize; antivirus scans usually settle after a few minutes.",
                    "TWEAKS > PROCESSOS EM SEGUNDO PLANO mostra a lista ao vivo. Feche ou desinstale o que você não reconhece; varreduras de antivírus costumam acalmar em alguns minutos."),
    "fx.bg_cpu.g": ("more CPU for the game", "mais CPU para o jogo"),
    "fx.ram.t": ("RAM nearly full at idle", "RAM quase cheia no idle"),
    "fx.ram.y": ("%.0f%% used with no game running. Top: %s.", "%.0f%% usada sem jogo aberto. Maiores: %s."),
    "fx.ram.h": ("Close browser tabs and launchers before playing. If it stays high, check the top processes for a leak.",
                 "Feche abas do navegador e launchers antes de jogar. Se continuar alta, confira os maiores processos atrás de vazamento."),
    "fx.ram.g": ("no paging stutter", "sem stutter de paginação"),
    "fx.bloat.t": ("Preinstalled or unwanted software", "Software pré-instalado ou indesejado"),
    "fx.bloat.y": ("%d found: %s.", "%d encontrados: %s."),
    "fx.bloat.h": ("CLEANER > PROGRAMS lists them with an uninstall button. Nothing is removed automatically.",
                   "LIMPEZA > PROGRAMAS lista tudo com botão de desinstalar. Nada é removido automaticamente."),
    "fx.bloat.g": ("less clutter and background load", "menos tralha e carga em segundo plano"),
    "fx.av.t": ("Third-party antivirus installed", "Antivírus de terceiros instalado"),
    "fx.av.y": ("Found: %s. Windows Defender is enough for most people; antivirus suites add background services, popups and scan load.",
                "Encontrado: %s. O Windows Defender basta para a maioria; suítes de antivírus adicionam serviços em segundo plano, popups e carga de varredura."),
    "fx.av.h": ("Keep one. If it came preinstalled as a trial, uninstall it in CLEANER > PROGRAMS and Defender takes over by itself.",
                "Fique com um. Se veio pré-instalado como teste, desinstale em LIMPEZA > PROGRAMAS e o Defender assume sozinho."),
    "fx.av.g": ("less background load", "menos carga em segundo plano"),
    "fx.not_kept": ("%s: Windows did not keep the change (blocked by a policy, or the setting does not exist on this PC).",
                    "%s: o Windows não manteve a mudança (bloqueada por política, ou o ajuste não existe neste PC)."),
    "fx.junk.t": ("Junk files", "Arquivos inúteis"),
    "fx.junk.y": ("%s of caches, temp files, update leftovers and crash dumps can go.", "%s de caches, temporários, sobras de atualização e dumps podem ir embora."),
    "fx.junk.h": ("CLEAN deletes the found categories (CLEANER > JUNK shows each one). Files in use are skipped. The Recycle Bin is left alone here; empty it in CLEANER if you want.",
                  "LIMPAR apaga as categorias encontradas (LIMPEZA > ARQUIVOS mostra cada uma). Arquivos em uso são pulados. A Lixeira fica de fora aqui; esvazie pela LIMPEZA se quiser."),
    "fx.junk.g": ("free space", "espaço livre"),
    "fx.disk_low.t": ("System drive almost full", "Disco do sistema quase cheio"),
    "fx.disk_low.y": ("%s: has %s free (%d%%). Windows Update, shader caches and the page file need room.",
                      "%s: tem %s livres (%d%%). Windows Update, caches de shader e o arquivo de paginação precisam de espaço."),
    "fx.disk_low.h": ("Run the junk cleaner, then CLEANER > DISK to find the biggest folders and files.",
                      "Rode a limpeza, depois LIMPEZA > DISCO para achar as maiores pastas e arquivos."),
    "fx.disk_low.g": ("no failed updates or full-disk stutter", "sem atualização falhando nem stutter de disco cheio"),
    "fx.hiberfil.t": ("Hibernation file", "Arquivo de hibernação"),
    "fx.hiberfil.y": ("hiberfil.sys uses %s.", "O hiberfil.sys ocupa %s."),
    "fx.hiberfil.h": ("Turning hibernation off deletes it and also disables Fast Startup (clean boots every time). You lose Hibernate in the power menu. Reversible.",
                      "Desligar a hibernação apaga o arquivo e também desliga a Inicialização Rápida (boot limpo sempre). Você perde Hibernar no menu de energia. Reversível."),
    "fx.hiberfil.g": ("free space", "espaço livre"),
    "fx.ssd.t": ("Drive health warning", "Alerta de saúde do disco"),
    "fx.ssd.y": ("%s reports: %s.", "%s informa: %s."),
    "fx.ssd.h": ("Back up now. Then check the drive with the manufacturer's tool. Wear above 80% or a growing error count means replacement soon.",
                 "Faça backup agora. Depois confira o disco com a ferramenta do fabricante. Desgaste acima de 80% ou contagem de erros crescendo significa trocar logo."),
    "fx.ssd.g": ("your data", "seus dados"),
    "fx.trim.t": ("TRIM is disabled", "TRIM desativado"),
    "fx.trim.y": ("Windows is not sending TRIM to SSDs, which slows writes over time.", "O Windows não está mandando TRIM para os SSDs, o que deixa as gravações lentas com o tempo."),
    "fx.trim.h": ("One click turns it back on (fsutil behavior set DisableDeleteNotify 0).", "Um clique liga de novo (fsutil behavior set DisableDeleteNotify 0)."),
    "fx.trim.g": ("sustained SSD speed", "velocidade do SSD sustentada"),
    "fx.hdd_games.t": ("Games on a hard disk", "Jogos em HD mecânico"),
    "fx.hdd_games.y": ("Installed on an HDD: %s. Loading and texture streaming stutter on spinning disks.",
                       "Instalados em HD: %s. Carregamento e streaming de texturas engasgam em disco mecânico."),
    "fx.hdd_games.h": ("Steam: right click the game > Properties > Installed Files > Move install folder, then pick a library on an SSD.",
                       "Steam: clique direito no jogo > Propriedades > Arquivos instalados > Mover pasta de instalação, e escolha uma biblioteca num SSD."),
    "fx.hdd_games.g": ("faster loads, less streaming stutter", "carregamento mais rápido, menos stutter de streaming"),
    "fx.pagefile.t": ("No page file", "Sem arquivo de paginação"),
    "fx.pagefile.y": ("The page file is disabled. Many games crash or stutter without one, even with plenty of RAM.",
                      "O arquivo de paginação está desativado. Muitos jogos crasham ou engasgam sem ele, mesmo com bastante RAM."),
    "fx.pagefile.h": ("System Properties > Advanced > Performance > Advanced > Virtual memory: Automatically manage. Reboot.",
                      "Propriedades do Sistema > Avançado > Desempenho > Avançado > Memória virtual: Gerenciar automaticamente. Reinicie."),
    "fx.pagefile.g": ("no out-of-memory crashes", "sem crash por falta de memória"),
    "fx.wifi.t": ("Wi-Fi is adding latency", "O Wi-Fi está adicionando latência"),
    "fx.wifi.y": ("Signal %d%%, %s GHz band. Router ping %.1f ms with %.1f ms jitter and %.1f%% loss.",
                  "Sinal %d%%, banda %s GHz. Ping do roteador %.1f ms com %.1f ms de jitter e %.1f%% de perda."),
    "fx.wifi.h": ("Ethernet is the fix. If Wi-Fi is the only option: 5 or 6 GHz band, closer to the router, nothing else downloading.",
                  "Cabo de rede é a solução. Se só houver Wi-Fi: banda de 5 ou 6 GHz, mais perto do roteador, nada mais baixando."),
    "fx.wifi.g": ("stable ping", "ping estável"),
    "fx.isp.t": ("Internet path is unstable", "Caminho da internet instável"),
    "fx.isp.y": ("To 1.1.1.1: %.1f ms average, %.1f ms jitter, %.1f%% loss, while the router link is clean.",
                 "Até 1.1.1.1: %.1f ms de média, %.1f ms de jitter, %.1f%% de perda, enquanto o link com o roteador está limpo."),
    "fx.isp.h": ("The problem is past your router: restart the modem, check other devices downloading, call the ISP if it persists.",
                 "O problema está depois do roteador: reinicie o modem, veja outros aparelhos baixando, ligue para o provedor se continuar."),
    "fx.isp.g": ("fewer lag spikes", "menos picos de lag"),
    "fx.dpc.t": ("High DPC / interrupt time", "Tempo alto de DPC / interrupção"),
    "fx.dpc.y": ("At idle, DPC takes %.2f%% and interrupts %.2f%% of CPU time. Above about 2%% a driver is misbehaving.",
                 "Em idle, DPC usa %.2f%% e interrupções %.2f%% do tempo de CPU. Acima de uns 2%% algum driver está se comportando mal."),
    "fx.dpc.h": ("Update chipset, Wi-Fi, audio and GPU drivers. OPEN goes to LatencyMon, which names the exact driver.",
                 "Atualize os drivers de chipset, Wi-Fi, áudio e GPU. ABRIR leva ao LatencyMon, que aponta o driver exato."),
    "fx.dpc.g": ("fewer audio pops and micro-stutters", "menos estalos de áudio e micro-stutters"),
})

# ---- v2 keys: OPTIMIZE, STRESS, CLEANER pages, dashboard scan card ------------------------------
T.update({
    "nav.optimize": ("OPTIMIZE", "OTIMIZAR"),
    "nav.cleaner": ("CLEANER", "LIMPEZA"),
    "nav.stress": ("STRESS TEST", "STRESS"),
    "st.nonumpy": ("NO NUMPY: SLOW STRESS PATH", "SEM NUMPY: STRESS LENTO"),

    "fx.safe": ("SAFE", "SEGURO"),
    "fx.tradeoff": ("TRADE-OFF", "CONTRAPARTIDA"),
    "fx.working": ("WORKING...", "APLICANDO..."),
    "fx.undo": ("UNDO", "DESFAZER"),
    "fx.done": ("DONE", "FEITO"),
    "fx.partial": ("PARTIAL", "PARCIAL"),
    "fx.open": ("TO DO", "PENDENTE"),
    "fx.fix": ("FIX", "CORRIGIR"),
    "fx.run": ("RUN", "RODAR"),
    "fx.guided": ("GUIDED", "GUIADO"),
    "fx.go": ("GO", "IR"),
    "fx.openbtn": ("OPEN", "ABRIR"),
    "fx.undone": ("Undone: the original values are back.", "Desfeito: os valores originais voltaram."),
    "fx.applied_msg": ("Applied. UNDO puts the original value back.", "Aplicado. DESFAZER volta o valor original."),
    "sp.no_data": ("waiting for data", "aguardando dados"),
    "cl.clean": ("CLEAN", "LIMPAR"),
    "cl.rebuilds": ("REBUILDS", "RECRIA"),
    "cl.privacy": ("PRIVACY", "PRIVACIDADE"),
    "cl.running": ("%s IS OPEN", "%s ABERTO"),
    "cl.free": ("free", "livres"),
    "cl.cleaned": ("Freed %s: %d files deleted, %d skipped (in use or protected).", "Liberados %s: %d arquivos apagados, %d pulados (em uso ou protegidos)."),

    "op.title": ("OPTIMIZE", "OTIMIZAR"),
    "op.sub": ("One scan measures the whole PC and turns it into a fix list. Every fix shows its evidence, and every one-click fix can be undone.",
               "Um scan mede o PC inteiro e transforma em uma lista de ajustes. Todo ajuste mostra a evidência, e todo ajuste de um clique pode ser desfeito."),
    "op.score": ("PC SCORE", "NOTA DO PC"),
    "op.score_cap": ("OF 100", "DE 100"),
    "op.scan": ("FULL SCAN", "SCAN COMPLETO"),
    "op.scan_d": ("Reads displays, power, security, latency, background load, startup, services, storage, games, network and junk. About 30 s; the options below add more.",
                  "Lê monitores, energia, segurança, latência, carga em segundo plano, inicialização, serviços, armazenamento, jogos, rede e arquivos inúteis. Uns 30 s; as opções abaixo adicionam mais."),
    "op.opt.net": ("Network test (router and internet ping, about 3 s)", "Teste de rede (ping do roteador e da internet, uns 3 s)"),
    "op.opt.junk": ("Junk analysis (sizes only, nothing is deleted)", "Análise de arquivos inúteis (só tamanhos, nada é apagado)"),
    "op.opt.bench": ("Synthetic benchmark (+25 s)", "Benchmark sintético (+25 s)"),
    "op.opt.stress": ("CPU + GPU stress test for thermals (+60 s, fans will spin up)", "Teste de stress CPU + GPU para temperatura (+60 s, os fans vão acelerar)"),
    "op.run": ("RUN FULL SCAN", "RODAR SCAN COMPLETO"),
    "op.fixes": ("FIX LIST", "LISTA DE AJUSTES"),
    "op.fix_all": ("FIX ALL SAFE", "CORRIGIR TODOS OS SEGUROS"),
    "op.undo_all": ("UNDO EVERYTHING", "DESFAZER TUDO"),
    "op.all": ("ALL", "TODOS"),
    "op.where": ("WHAT GOES WHERE", "O QUE VAI ONDE"),
    "op.where_d": ("Which GPU each game uses, which drive it lives on, and what starts with Windows.",
                   "Qual GPU cada jogo usa, em qual disco ele está, e o que inicia com o Windows."),
    "op.col.game": ("GAME", "JOGO"),
    "op.col.store": ("STORE", "LOJA"),
    "op.col.drive": ("DRIVE", "DISCO"),
    "op.col.gpu": ("GPU PREFERENCE", "PREFERÊNCIA DE GPU"),
    "op.pref0": ("Let Windows decide", "Deixar o Windows decidir"),
    "op.pref1": ("Power saving (integrated)", "Economia de energia (integrada)"),
    "op.pref2": ("High performance (dedicated)", "Alto desempenho (dedicada)"),
    "op.pin_all": ("PIN ALL TO THE DEDICATED GPU", "FIXAR TODOS NA GPU DEDICADA"),
    "op.add_game": ("ADD GAME EXE", "ADICIONAR EXE DE JOGO"),
    "op.gpu_settings": ("WINDOWS GRAPHICS SETTINGS", "CONFIGURAÇÕES DE GRÁFICOS"),
    "op.drives": ("DRIVES", "DISCOS"),
    "op.open_startup": ("OPEN STARTUP MANAGER", "ABRIR GERENCIADOR DE INICIALIZAÇÃO"),
    "op.startup_line": ("%d startup entries, %d enabled, %d flagged to disable.", "%d itens de inicialização, %d ativos, %d marcados para desativar."),
    "op.at": ("AUTO-TUNE", "AUTO-TUNE"),
    "op.at_run": ("RUN AUTO-TUNE", "RODAR AUTO-TUNE"),
    "op.at_never": ("Not run yet.", "Ainda não rodou."),
    "op.at_last": ("Last run %s: switched to %s (%+.1f%% vs current).", "Última vez %s: mudou para %s (%+.1f%% vs atual)."),
    "op.at_last_keep": ("Last run %s: kept the current setup (best alternative %+.1f%%, the bar was %.1f%%).",
                        "Última vez %s: manteve a configuração atual (melhor alternativa %+.1f%%, a régua era %.1f%%)."),
    "op.at_done_keep": ("Auto-tune done: the current setup stays (best alternative %+.1f%%, the bar was %.1f%%).",
                        "Auto-tune concluído: a configuração atual fica (melhor alternativa %+.1f%%, a régua era %.1f%%)."),
    "op.at_skipped": ("NOT AVAILABLE", "INDISPONÍVEL"),
    "op.at_done_none": ("Auto-tune done: Windows would not switch to any alternative power setup on this PC, so the current one stays.",
                        "Auto-tune concluído: o Windows não aceitou nenhuma configuração de energia alternativa neste PC, então a atual fica."),
    "op.at_last_none": ("Last run %s: Windows would not switch to any alternative power setup on this PC; the current one stays.",
                        "Última vez %s: o Windows não aceitou nenhuma configuração de energia alternativa neste PC; a atual fica."),
    "op.at_winner": ("WINNER", "VENCEDOR"),
    "op.at_running": ("Measuring, keep the PC idle...", "Medindo, deixe o PC parado..."),
    "op.at_done": ("Auto-tune done: %s (%+.1f%%).", "Auto-tune concluído: %s (%+.1f%%)."),
    "op.confirm_at": ("Auto-tune loads the CPU to 100% for about 2 minutes and switches power settings while it measures. Plug the laptop in and close games. Start?",
                      "O auto-tune coloca a CPU em 100% por uns 2 minutos e troca as configurações de energia enquanto mede. Ligue o notebook na tomada e feche jogos. Começar?"),
    "op.col.cfg": ("CONFIGURATION", "CONFIGURAÇÃO"),
    "op.col.mhz": ("CLOCK MHz", "CLOCK MHz"),
    "op.col.limit": ("LIMIT %", "LIMITE %"),
    "op.col.result": ("RESULT", "RESULTADO"),
    "op.details": ("SCAN DETAILS", "DETALHES DO SCAN"),
    "op.no_scan": ("No scan yet.", "Nenhum scan ainda."),
    "op.no_scan_d": ("Press RUN FULL SCAN. VOLT measures first and only changes something when you click FIX.",
                     "Aperte RODAR SCAN COMPLETO. O VOLT mede primeiro e só muda algo quando você clica em CORRIGIR."),
    "op.meta": ("Scanned %s in %.1f s. The score updates as you fix things; RUN FULL SCAN again to re-measure.",
                "Escaneado em %s em %.1f s. A nota atualiza conforme você corrige; RODE O SCAN de novo para medir outra vez."),
    "op.not_tested": ("n/t", "n/t"),
    "op.counts": ("%d items: %d done, %d one-click fixes waiting, %d guided.", "%d itens: %d feitos, %d ajustes de um clique pendentes, %d guiados."),
    "op.none_here": ("Nothing in this category.", "Nada nesta categoria."),
    "op.d.display": ("DISPLAY", "MONITOR"),
    "op.d.power": ("POWER", "ENERGIA"),
    "op.d.mode": ("mode", "modo"),
    "op.d.battery": ("battery", "bateria"),
    "op.d.gpu": ("GPU", "GPU"),
    "op.d.security": ("SECURITY", "SEGURANÇA"),
    "op.d.hvci": ("memory integrity", "integridade de memória"),
    "op.d.latency": ("LATENCY", "LATÊNCIA"),
    "op.d.background": ("BACKGROUND", "SEG. PLANO"),
    "op.d.network": ("NETWORK", "REDE"),
    "op.d.drive": ("DRIVE", "DISCO"),
    "op.d.stress": ("STRESS", "STRESS"),
    "op.busy": ("Another task is still running on this page.", "Outra tarefa ainda está rodando nesta página."),
    "op.confirm_risky": ("'%s' is a trade-off, not a free win. Apply it anyway?", "'%s' é uma troca, não um ganho de graça. Aplicar mesmo assim?"),
    "op.confirm_clean": ("%s\n\nDelete these files now? Files in use are skipped.", "%s\n\nApagar esses arquivos agora? Arquivos em uso são pulados."),
    "op.app_fail": ("Could not start %s.", "Não foi possível abrir %s."),
    "op.confirm_all": ("Apply %d safe fixes? A System Restore point is created first, and each fix can be undone from this page.",
                       "Aplicar %d ajustes seguros? Um ponto de restauração do sistema é criado antes, e cada ajuste pode ser desfeito nesta página."),
    "op.rp_ok": ("restore point created", "ponto de restauração criado"),
    "op.rp_skip": ("no restore point (%s); VOLT's own backup still covers every change", "sem ponto de restauração (%s); o backup do próprio VOLT cobre toda mudança"),
    "op.rp_unknown": ("System Restore is off or unavailable", "a Restauração do Sistema está desligada ou indisponível"),
    "op.all_done": ("%d fixes applied, %s.", "%d ajustes aplicados, %s."),
    "op.reboot_note": ("Some of them need a reboot.", "Alguns precisam reiniciar."),
    "op.confirm_undo_all": ("Put back every tweak and every fix VOLT ever applied (power, registry, services, startup apps, GPU preferences, refresh rate)?",
                            "Voltar todo tweak e todo ajuste que o VOLT já aplicou (energia, registro, serviços, apps de inicialização, preferências de GPU, taxa do monitor)?"),
    "op.undo_done": ("%d changes reverted.", "%d mudanças revertidas."),
    "op.starting": ("Starting...", "Iniciando..."),
    "op.stopping": ("Stopping after the current step...", "Parando depois da etapa atual..."),
    "op.step": ("Step %d of %d: %s", "Etapa %d de %d: %s"),
    "op.stopped": ("Scan stopped.", "Scan interrompido."),
    "op.scan_done": ("Scan done in %.1f s: %d items.", "Scan concluído em %.1f s: %d itens."),
    "op.pin_none": ("Every game is already on the dedicated GPU.", "Todos os jogos já estão na GPU dedicada."),
    "op.pinned": ("%d games pinned to the dedicated GPU.", "%d jogos fixados na GPU dedicada."),

    "sp.title": ("STRESS TEST", "TESTE DE STRESS"),
    "sp.sub": ("Loads CPU, RAM and GPU to 100% and watches clocks, firmware limits, temperatures and computation errors. Close games first; laptops on the charger.",
               "Coloca CPU, RAM e GPU em 100% e observa clocks, limites do firmware, temperaturas e erros de cálculo. Feche os jogos antes; notebooks na tomada."),
    "sp.test": ("TEST", "TESTE"),
    "sp.kind.cpu": ("CPU", "CPU"),
    "sp.kind.ram": ("RAM", "RAM"),
    "sp.kind.gpu": ("GPU", "GPU"),
    "sp.kind.combo": ("CPU + GPU", "CPU + GPU"),
    "sp.kind.full": ("FULL SYSTEM", "SISTEMA COMPLETO"),
    "sp.kind.cpu_d": ("Every thread runs float64 matrix math (the LINPACK kind of load) and checks every result against a reference. Finds unstable undervolts and shows how the clock holds up.",
                      "Todas as threads rodam matemática de matriz float64 (carga tipo LINPACK) e conferem cada resultado com uma referência. Acha undervolt instável e mostra como o clock se sustenta."),
    "sp.kind.ram_d": ("Fills about half of the free RAM with patterns, reads it back and counts every wrong 64-bit word. A quick check, not a replacement for MemTest86.",
                      "Preenche cerca de metade da RAM livre com padrões, lê de volta e conta toda palavra de 64 bits errada. Uma checagem rápida, não substitui o MemTest86."),
    "sp.kind.gpu_d": ("Renders a raymarched fractal as fast as the GPU can and re-renders a fixed frame every few seconds: any pixel difference is a GPU computation error.",
                      "Renderiza um fractal com raymarching o mais rápido que a GPU consegue e re-renderiza um quadro fixo a cada poucos segundos: qualquer pixel diferente é erro de cálculo da GPU."),
    "sp.kind.combo_d": ("CPU and GPU together: the worst case for a laptop, where both share the same cooling. This is the one that shows real gaming thermals.",
                        "CPU e GPU juntas: o pior caso para um notebook, onde as duas dividem a mesma refrigeração. É o que mostra a temperatura real de jogo."),
    "sp.kind.full_d": ("CPU, RAM and GPU at once. Maximum power draw and heat.", "CPU, RAM e GPU ao mesmo tempo. Consumo e calor máximos."),
    "sp.duration": ("DURATION", "DURAÇÃO"),
    "sp.start": ("START", "INICIAR"),
    "sp.live": ("LIVE", "AO VIVO"),
    "sp.charts": ("TELEMETRY", "TELEMETRIA"),
    "sp.result": ("RESULT", "RESULTADO"),
    "sp.history": ("HISTORY", "HISTÓRICO"),
    "sp.t.cpu": ("CPU LOAD", "CARGA CPU"),
    "sp.t.pclk": ("P-CORE CLOCK", "CLOCK P-CORE"),
    "sp.t.limit": ("PERF LIMIT", "LIMITE DESEMP."),
    "sp.t.tz": ("THERMAL ZONE", "ZONA TÉRMICA"),
    "sp.t.gflops": ("GFLOPS", "GFLOPS"),
    "sp.t.gpu": ("GPU LOAD", "CARGA GPU"),
    "sp.t.gclk": ("GPU CLOCK", "CLOCK GPU"),
    "sp.t.gtemp": ("GPU TEMP", "TEMP GPU"),
    "sp.t.gpow": ("GPU POWER", "POTÊNCIA GPU"),
    "sp.t.err": ("ERRORS", "ERROS"),
    "sp.ch.clk": ("CLOCKS (MHz)", "CLOCKS (MHz)"),
    "sp.ch.tmp": ("TEMPERATURE, LIMIT AND POWER", "TEMPERATURA, LIMITE E POTÊNCIA"),
    "sp.ch.work": ("THROUGHPUT", "VAZÃO"),
    "sp.col.test": ("TEST", "TESTE"),
    "sp.col.time": ("TIME", "TEMPO"),
    "sp.col.stab": ("STABILITY", "ESTABILIDADE"),
    "sp.col.cpu": ("CPU", "CPU"),
    "sp.col.gpu": ("GPU", "GPU"),
    "sp.col.peak": ("PEAK TEMP", "TEMP PICO"),
    "sp.v.pass": ("STABLE: 0 ERRORS", "ESTÁVEL: 0 ERROS"),
    "sp.v.fail": ("ERRORS FOUND", "ERROS ENCONTRADOS"),
    "sp.v.cpu_none": ("CPU: HOLDS ITS CLOCK", "CPU: SEGURA O CLOCK"),
    "sp.v.cpu_mild": ("CPU: MILD CLOCK DROP", "CPU: QUEDA LEVE DE CLOCK"),
    "sp.v.cpu_heavy": ("CPU: HEAVY CLOCK DROP", "CPU: QUEDA FORTE DE CLOCK"),
    "sp.v.cpu_na": ("CPU: NO CLOCK DATA", "CPU: SEM DADOS DE CLOCK"),
    "sp.v.gpu_ok": ("GPU: OK", "GPU: OK"),
    "sp.v.gpu_power": ("GPU: AT ITS POWER CAP", "GPU: NO TETO DE POTÊNCIA"),
    "sp.v.gpu_thermal": ("GPU: THERMAL LIMIT", "GPU: LIMITE TÉRMICO"),
    "sp.v.gpu_igpu": ("GPU: RAN ON THE INTEGRATED GPU", "GPU: RODOU NA INTEGRADA"),
    "sp.v.gpu_drop": ("GPU: CLOCK DROP", "GPU: QUEDA DE CLOCK"),
    "sp.v.gpu_low": ("GPU: LOW LOAD", "GPU: CARGA BAIXA"),
    "sp.v.gpu_na": ("GPU: NO DATA", "GPU: SEM DADOS"),
    "sp.vs.pass": ("PASS", "OK"),
    "sp.vs.fail": ("ERRORS", "ERROS"),
    "sp.vs.cpu_none": ("holds clock", "segura clock"),
    "sp.vs.cpu_mild": ("mild drop", "queda leve"),
    "sp.vs.cpu_heavy": ("heavy drop", "queda forte"),
    "sp.vs.cpu_na": ("no data", "sem dados"),
    "sp.vs.gpu_ok": ("ok", "ok"),
    "sp.vs.gpu_power": ("power cap", "teto de potência"),
    "sp.vs.gpu_thermal": ("thermal limit", "limite térmico"),
    "sp.vs.gpu_igpu": ("integrated GPU", "GPU integrada"),
    "sp.vs.gpu_drop": ("clock drop", "queda de clock"),
    "sp.vs.gpu_low": ("low load", "carga baixa"),
    "sp.vs.gpu_na": ("no data", "sem dados"),
    "sp.v.acpi": ("FIRMWARE THERMAL THROTTLING", "THROTTLING TÉRMICO DO FIRMWARE"),
    "sp.no_numpy": ("numpy is missing: the CPU test uses the pure Python path (lower power, still checks errors). VOLT.bat installs numpy.",
                    "numpy não encontrado: o teste de CPU usa o caminho em Python puro (menos potência, ainda confere erros). O VOLT.bat instala o numpy."),
    "sp.gpu_note": ("The GPU test opens a window with the fractal; ESC in that window stops it.", "O teste de GPU abre uma janela com o fractal; ESC nessa janela para."),
    "sp.battery": ("On battery: results will be far below what the laptop does on the charger.", "Na bateria: os resultados ficam bem abaixo do que o notebook faz na tomada."),
    "sp.running": ("Running %s for %d min...", "Rodando %s por %d min..."),
    "sp.stopping": ("Stopping...", "Parando..."),
    "sp.progress": ("%d / %d s  |  errors: %d", "%d / %d s  |  erros: %d"),
    "sp.saved": ("Stress test saved.", "Teste de stress salvo."),
    "sp.head": ("%s  |  %s  |  %d s", "%s  |  %s  |  %d s"),
    "sp.r.cpu_start": ("CLOCK AT START", "CLOCK NO INÍCIO"),
    "sp.r.cpu_end": ("CLOCK AT END", "CLOCK NO FIM"),
    "sp.r.drop": ("CLOCK DROP", "QUEDA DE CLOCK"),
    "sp.r.gflops": ("AVG GFLOPS", "GFLOPS MÉDIO"),
    "sp.r.limit": ("AVG PERF LIMIT", "LIMITE MÉDIO"),
    "sp.r.tz": ("THERMAL ZONE PEAK", "PICO ZONA TÉRMICA"),
    "sp.r.gclk": ("AVG GPU CLOCK", "CLOCK GPU MÉDIO"),
    "sp.r.gtemp": ("GPU TEMP PEAK", "PICO TEMP GPU"),
    "sp.r.gpow": ("AVG GPU POWER", "POTÊNCIA GPU MÉDIA"),
    "sp.r.errors": ("ERRORS CPU/RAM/GPU", "ERROS CPU/RAM/GPU"),
    "sp.tz_static": ("static sensor", "sensor estático"),
    "sp.renderer": ("GPU renderer: %s", "Renderer da GPU: %s"),
    "sp.workers": ("%d CPU workers, numpy %s, results compared %s.", "%d workers de CPU, numpy %s, resultados comparados %s."),
    "sp.np_yes": ("yes", "sim"),
    "sp.np_no": ("no (pure Python path)", "não (caminho em Python puro)"),
    "sp.exact": ("bit-for-bit", "bit a bit"),
    "sp.tolerant": ("with a tiny tolerance (BLAS not bit-reproducible here)", "com tolerância mínima (BLAS não reproduz bit a bit aqui)"),
    "sp.ram_tested": ("%.1f GB of RAM pattern-tested.", "%.1f GB de RAM testados com padrões."),
    "sp.all_good": ("Nothing to fix from this test.", "Nada a corrigir por este teste."),

    "cl.title": ("CLEANER", "LIMPEZA"),
    "cl.sub": ("Junk files, startup apps, programs, disk usage and background services. ANALYZE first: nothing is deleted until you press CLEAN, and files in use are skipped.",
               "Arquivos inúteis, apps de inicialização, programas, uso de disco e serviços em segundo plano. ANALISE primeiro: nada é apagado até você apertar LIMPAR, e arquivos em uso são pulados."),
    "cl.tab.junk": ("JUNK FILES", "ARQUIVOS"),
    "cl.tab.startup": ("STARTUP", "INICIALIZAÇÃO"),
    "cl.tab.programs": ("PROGRAMS", "PROGRAMAS"),
    "cl.tab.disk": ("DISK", "DISCO"),
    "cl.tab.services": ("SERVICES", "SERVIÇOS"),
    "cl.summary": ("JUNK FILES", "ARQUIVOS INÚTEIS"),
    "cl.analyze": ("ANALYZE", "ANALISAR"),
    "cl.clean_sel": ("CLEAN SELECTED", "LIMPAR SELECIONADOS"),
    "cl.sel_rec": ("RECOMMENDED", "RECOMENDADOS"),
    "cl.sel_all": ("ALL", "TODOS"),
    "cl.sel_none": ("NONE", "NENHUM"),
    "cl.analyzed": ("Analysis done. Tick what you want gone and press CLEAN SELECTED.", "Análise concluída. Marque o que quer apagar e aperte LIMPAR SELECIONADOS."),
    "cl.analyzing": ("Analyzing...", "Analisando..."),
    "cl.nothing": ("Nothing selected to clean.", "Nada selecionado para limpar."),
    "cl.confirm": ("Delete the files of %d categories (%s)? Files in use are skipped.", "Apagar os arquivos de %d categorias (%s)? Arquivos em uso são pulados."),
    "cl.admin_skipped": ("%d categories need admin (start VOLT with VOLT.bat).", "%d categorias precisam de admin (abra o VOLT pelo VOLT.bat)."),
    "cl.closed_skipped": ("Skipped because a browser is open: %s.", "Pulado porque há navegador aberto: %s."),
    "cl.cleaning": ("Cleaning...", "Limpando..."),
    "cl.confirm_bin": ("This includes emptying the Recycle Bin.", "Isso inclui esvaziar a Lixeira."),
    "cl.not_analyzed": ("not analyzed yet", "ainda não analisado"),
    "cl.total_d": ("selected in %d categories  |  %s found in total", "selecionados em %d categorias  |  %s encontrados no total"),
    "cl.last": ("Last clean %s: %s. VOLT has freed %s so far.", "Última limpeza %s: %s. O VOLT já liberou %s."),
    "cl.deep": ("DEEP CLEAN", "LIMPEZA PROFUNDA"),
    "cl.deep.dism": ("Windows component store (DISM)", "Repositório de componentes do Windows (DISM)"),
    "cl.deep.dism_d": ("Removes superseded Windows update components with DISM /StartComponentCleanup. Safe, official, slow (5 to 20 min). Needs admin.",
                       "Remove componentes de atualização substituídos com DISM /StartComponentCleanup. Seguro, oficial, lento (5 a 20 min). Precisa admin."),
    "cl.deep.hiber": ("Hibernation (hiberfil.sys)", "Hibernação (hiberfil.sys)"),
    "cl.deep.hiber_d": ("On = hibernation and Fast Startup enabled. Off deletes the file and frees its space.",
                        "Ligado = hibernação e Inicialização Rápida ativas. Desligar apaga o arquivo e libera o espaço."),
    "cl.deep.hiber_size": ("Current size: %s.", "Tamanho atual: %s."),
    "cl.deep.winold": ("Previous Windows installation", "Instalação anterior do Windows"),
    "cl.deep.winold_d": ("Windows.old can only be removed by Windows' own Disk Cleanup (Clean up system files).",
                         "O Windows.old só pode ser removido pela Limpeza de Disco do próprio Windows (Limpar arquivos do sistema)."),
    "cl.deep.winold_found": ("Windows.old found.", "Windows.old encontrado."),
    "cl.deep.winold_none": ("Not present.", "Não existe."),
    "cl.deep.sense": ("Storage Sense", "Sensor de Armazenamento"),
    "cl.deep.sense_d": ("Windows' own automatic cleanup of temp files and the Recycle Bin on a schedule.",
                        "Limpeza automática do próprio Windows de temporários e Lixeira em agenda."),
    "cl.run": ("RUN", "RODAR"),
    "cl.open_cleanmgr": ("OPEN DISK CLEANUP", "ABRIR LIMPEZA DE DISCO"),
    "cl.open_settings": ("OPEN SETTINGS", "ABRIR CONFIGURAÇÕES"),
    "cl.dism_q": ("Run DISM component cleanup now? It takes 5 to 20 minutes and uses the disk heavily.",
                  "Rodar a limpeza de componentes do DISM agora? Leva de 5 a 20 minutos e usa muito o disco."),
    "cl.dism_done": ("Component store cleanup finished.", "Limpeza do repositório de componentes concluída."),
    "cl.dism_running": ("DISM is running, this takes a while...", "O DISM está rodando, isso demora..."),
    "cl.hib_q": ("Turn hibernation off and delete hiberfil.sys? Fast Startup is disabled too.",
                 "Desligar a hibernação e apagar o hiberfil.sys? A Inicialização Rápida também é desligada."),
    "cl.su_title": ("STARTUP APPS", "APPS DE INICIALIZAÇÃO"),
    "cl.su_d": ("The switch is the same approval flag Task Manager uses: off stops the app from launching at logon, the program stays installed. Flagged ones are launchers, updaters and helpers you can start yourself.",
                "O botão é a mesma flag que o Gerenciador de Tarefas usa: desligado impede o app de abrir no logon, o programa continua instalado. Os marcados são launchers, atualizadores e ajudantes que você pode abrir sozinho."),
    "cl.su_disable": ("DISABLE FLAGGED", "DESATIVAR MARCADOS"),
    "cl.su_taskmgr": ("TASK MANAGER", "GERENCIADOR DE TAREFAS"),
    "cl.su_list": ("ENTRIES", "ITENS"),
    "cl.su_count": ("%d entries, %d start with Windows, %d flagged to disable.", "%d itens, %d iniciam com o Windows, %d marcados para desativar."),
    "cl.su_loading": ("Reading startup entries...", "Lendo itens de inicialização..."),
    "cl.su_folder": ("FOLDER", "PASTA"),
    "cl.su_store": ("STORE APP", "APP DA LOJA"),
    "cl.su_running": ("running  %.0f MB", "aberto  %.0f MB"),
    "cl.su_confirm": ("Disable %d startup apps? %s", "Desativar %d apps de inicialização? %s"),
    "cl.su_done": ("%d startup apps disabled.", "%d apps de inicialização desativados."),
    "cl.v.off": ("NOT NEEDED", "DISPENSÁVEL"),
    "cl.v.keep": ("KEEP", "MANTER"),
    "cl.v.you": ("YOUR CALL", "VOCÊ DECIDE"),
    "cl.pr_title": ("INSTALLED PROGRAMS", "PROGRAMAS INSTALADOS"),
    "cl.pr_d": ("UNINSTALL runs the program's own uninstaller. Nothing is removed automatically.",
                "DESINSTALAR roda o desinstalador do próprio programa. Nada é removido automaticamente."),
    "cl.pr_search": ("search name or publisher", "buscar nome ou fabricante"),
    "cl.pr_flagged": ("flagged only", "só marcados"),
    "cl.pr_uninstall": ("UNINSTALL SELECTED", "DESINSTALAR SELECIONADO"),
    "cl.pr_loading": ("Reading installed programs and Store apps...", "Lendo programas instalados e apps da Loja..."),
    "cl.pr_count": ("%d programs, %d flagged as bloat.", "%d programas, %d marcados como tralha."),
    "cl.pr_pick": ("Select a program in the list first.", "Selecione um programa na lista antes."),
    "cl.pr_confirm": ("Start the uninstaller for: %s?", "Abrir o desinstalador de: %s?"),
    "cl.pr_started": ("uninstaller started", "desinstalador aberto"),
    "cl.col.name": ("NAME", "NOME"),
    "cl.col.pub": ("PUBLISHER", "FABRICANTE"),
    "cl.col.size": ("SIZE", "TAMANHO"),
    "cl.col.date": ("INSTALLED", "INSTALADO"),
    "cl.col.verdict": ("VERDICT", "VEREDITO"),
    "cl.appx_title": ("STORE APPS (FLAGGED)", "APPS DA LOJA (MARCADOS)"),
    "cl.appx_d": ("Preinstalled Store apps. REMOVE uninstalls for your user; they can be reinstalled from the Microsoft Store.",
                  "Apps da Loja pré-instalados. REMOVER desinstala para o seu usuário; dá para reinstalar pela Microsoft Store."),
    "cl.appx_none": ("No flagged Store apps.", "Nenhum app da Loja marcado."),
    "cl.remove": ("REMOVE", "REMOVER"),
    "cl.appx_confirm": ("Remove %s for your user?", "Remover %s para o seu usuário?"),
    "cl.appx_removed": ("%s removed.", "%s removido."),
    "cl.dk_drives": ("DRIVES", "DISCOS"),
    "cl.dk_title": ("DISK ANALYZER", "ANALISADOR DE DISCO"),
    "cl.dk_d": ("Finds what is eating the space. Double-click a folder to go inside it. Links and junctions are not followed.",
                "Acha o que está comendo o espaço. Duplo clique numa pasta para entrar nela. Links e junções não são seguidos."),
    "cl.dk_scan": ("SCAN", "ESCANEAR"),
    "cl.dk_up": ("UP", "SUBIR"),
    "cl.dk_show": ("SHOW IN EXPLORER", "MOSTRAR NO EXPLORER"),
    "cl.dk_folders": ("BIGGEST FOLDERS", "MAIORES PASTAS"),
    "cl.dk_files": ("BIGGEST FILES", "MAIORES ARQUIVOS"),
    "cl.col.folder": ("FOLDER", "PASTA"),
    "cl.col.files": ("FILES", "ARQUIVOS"),
    "cl.col.file": ("FILE", "ARQUIVO"),
    "cl.dk_home": ("Your user folder (%s)", "Sua pasta de usuário (%s)"),
    "cl.dk_other": ("Other folder...", "Outra pasta..."),
    "cl.dk_ready": ("Pick a folder or drive and press SCAN.", "Escolha uma pasta ou disco e aperte ESCANEAR."),
    "cl.dk_done": ("%s: %s in %d files.", "%s: %s em %d arquivos."),
    "cl.dk_partial": ("(stopped early, partial result)", "(interrompido, resultado parcial)"),
    "cl.dk_progress": ("%d files, %s so far...", "%d arquivos, %s até agora..."),
    "cl.dk_scanning": ("Scanning %s...", "Escaneando %s..."),
    "cl.sv_title": ("BACKGROUND SERVICES", "SERVIÇOS EM SEGUNDO PLANO"),
    "cl.sv_d": ("Switch on = optimized (set to the target start type and stopped). Switch off puts back exactly what was there. SAFE ones have no downside; OPTIONAL ones trade a Windows feature for less background activity.",
                "Ligado = otimizado (no tipo de inicialização alvo e parado). Desligado volta exatamente o que havia. Os SEGUROS não têm contrapartida; os OPCIONAIS trocam um recurso do Windows por menos atividade em segundo plano."),
    "cl.sv_start": ("start", "início"),
    "cl.sv.automatic": ("automatic", "automático"),
    "cl.sv.manual": ("manual", "manual"),
    "cl.sv.disabled": ("disabled", "desativado"),
    "cl.sv.delayed": ("automatic (delayed)", "automático (atrasado)"),
    "cl.sv.running": ("running", "rodando"),
    "cl.sv.stopped": ("stopped", "parado"),
    "cl.sv_safe": ("SAFE", "SEGURO"),
    "cl.sv_optional": ("OPTIONAL", "OPCIONAL"),
    "cl.sv_target": ("target: %s", "alvo: %s"),
    "cl.sv_none": ("None of the listed services exist on this PC.", "Nenhum dos serviços listados existe neste PC."),

    "dash.scan": ("PC SCORE", "NOTA DO PC"),
    "dash.scan_never": ("Never scanned.", "Nunca escaneado."),
    "dash.scan_never_d": ("RUN FULL SCAN measures everything and builds your fix list.", "RODAR SCAN COMPLETO mede tudo e monta sua lista de ajustes."),
    "dash.scan_meta": ("Last scan %s  |  %d fixes waiting", "Último scan %s  |  %d ajustes pendentes"),
    "dash.open_fixes": ("OPEN FIX LIST", "ABRIR AJUSTES"),
    "dash.stress_btn": ("STRESS TEST", "TESTE DE STRESS"),
    "dash.clean_btn": ("CLEANER", "LIMPEZA"),
})


def tr(key, *args):
    pair = T.get(key)
    if pair is None:
        return key
    s = pair[1] if LANG["code"] == "pt" else pair[0]
    if args:
        try:
            return s % args
        except (TypeError, ValueError):
            return s
    return s


# ---------------------------------------------------------------------------
# Platform layer: subprocess helpers, registry, powercfg, netsh, nvidia-smi,
# hardware detection, anti-cheat detection, timer resolution, demo data.
# ---------------------------------------------------------------------------

def run_cmd(cmd, timeout=20):
    """Run a command without a console window. Returns (rc, stdout, stderr)."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, "", str(e)


def powershell_json(script, timeout=30):
    if not IS_WIN:
        return None
    rc, out, _ = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)
    if rc != 0 or not out.strip():
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def is_admin():
    if not IS_WIN:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


ADMIN = is_admin()


# ---- simulated state (dry run) --------------------------------------------
class SimState:
    def __init__(self):
        self.data = read_json(SIM_FILE, {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        write_json(SIM_FILE, self.data)

    def delete(self, key):
        if key in self.data:
            del self.data[key]
            write_json(SIM_FILE, self.data)


SIM = SimState()


# ---- registry --------------------------------------------------------------
HIVES = {"HKCU": "HKEY_CURRENT_USER", "HKLM": "HKEY_LOCAL_MACHINE"}


def _hive(name):
    return getattr(winreg, HIVES[name])


def reg_read(hive, path, name):
    """Returns (exists, value, type)."""
    if DRY_RUN:
        v = SIM.get("reg:%s\\%s\\%s" % (hive, path, name))
        if v is None:
            return False, None, None
        return True, v["v"], v["t"]
    try:
        with winreg.OpenKey(_hive(hive), path, 0, winreg.KEY_READ) as k:
            v, t = winreg.QueryValueEx(k, name)
            return True, v, t
    except FileNotFoundError:
        return False, None, None
    except OSError as e:
        log("reg_read %s\\%s\\%s: %s" % (hive, path, name, e))
        return False, None, None


def reg_write(hive, path, name, value, rtype):
    if DRY_RUN:
        SIM.set("reg:%s\\%s\\%s" % (hive, path, name), {"v": value, "t": rtype})
        return
    with winreg.CreateKeyEx(_hive(hive), path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, rtype, value)


def reg_delete(hive, path, name):
    if DRY_RUN:
        SIM.delete("reg:%s\\%s\\%s" % (hive, path, name))
        return
    try:
        with winreg.OpenKey(_hive(hive), path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except FileNotFoundError:
        pass


def reg_subkeys(hive, path):
    if DRY_RUN:
        return SIM.get("regkeys:%s\\%s" % (hive, path), ["{SIM-IFACE-1}", "{SIM-IFACE-2}"])
    out = []
    try:
        with winreg.OpenKey(_hive(hive), path, 0, winreg.KEY_READ) as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumKey(k, i))
                    i += 1
                except OSError:
                    break
    except OSError:
        pass
    return out


REG_DWORD = 4
REG_SZ = 1


# ---- powercfg --------------------------------------------------------------
GUID_ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
GUID_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
GUID_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
PROCTHROTTLEMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
SUB_USB = "2a737441-1930-4402-8d77-b2bebba308a3"
USB_SUSPEND = "48e6b7a6-50f5-4782-a5d4-53bb50f7e1d1"
SUB_PCIE = "501a4d13-42af-4429-9fd1-a8218c268e20"
PCIE_ASPM = "ee12f906-d277-404b-b6da-e5fa1a576df5"


def powercfg_active():
    """Returns (guid, name)."""
    if DRY_RUN:
        return SIM.get("pc:active", [GUID_BALANCED, "Balanced"])
    rc, out, _ = run_cmd(["powercfg", "/getactivescheme"])
    m = re.search(r"([0-9a-fA-F-]{36})\s*\((.*?)\)", out)
    if m:
        return m.group(1).lower(), m.group(2)
    return None, None


def powercfg_list():
    """Returns list of (guid, name)."""
    if DRY_RUN:
        return [(GUID_BALANCED, "Balanced"), (GUID_HIGH, "High performance")]
    rc, out, _ = run_cmd(["powercfg", "/list"])
    return [(g.lower(), n) for g, n in re.findall(r"([0-9a-fA-F-]{36})\s*\((.*?)\)", out)]


def powercfg_setactive(guid):
    if DRY_RUN:
        names = dict(powercfg_list())
        names[GUID_ULTIMATE] = "Ultimate Performance"
        SIM.set("pc:active", [guid, names.get(guid, guid)])
        return True
    rc, _, err = run_cmd(["powercfg", "/setactive", guid])
    return rc == 0


def powercfg_ensure_ultimate():
    """Returns the GUID of an Ultimate Performance scheme, duplicating it if needed."""
    for g, n in powercfg_list():
        if "ultimate" in n.lower() or "máximo" in n.lower() or "maximo" in n.lower():
            return g
    if DRY_RUN:
        return GUID_ULTIMATE
    rc, out, _ = run_cmd(["powercfg", "-duplicatescheme", GUID_ULTIMATE])
    m = re.search(r"([0-9a-fA-F-]{36})", out)
    if m:
        return m.group(1).lower()
    return None


def powercfg_get_index(sub, setting):
    """Current AC index of a setting in the active scheme, or None."""
    if DRY_RUN:
        return SIM.get("pc:%s:%s" % (sub, setting), None)
    rc, out, _ = run_cmd(["powercfg", "/query", "SCHEME_CURRENT", sub, setting])
    m = re.search(r"AC[^\n]*?:\s*0x([0-9a-fA-F]+)", out)
    if m:
        return int(m.group(1), 16)
    return None


def powercfg_set_index(sub, setting, value):
    if DRY_RUN:
        SIM.set("pc:%s:%s" % (sub, setting), int(value))
        return True
    rc1, _, _ = run_cmd(["powercfg", "/setacvalueindex", "SCHEME_CURRENT", sub, setting, str(int(value))])
    rc2, _, _ = run_cmd(["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", sub, setting, str(int(value))])
    run_cmd(["powercfg", "/setactive", "SCHEME_CURRENT"])
    return rc1 == 0


# ---- netsh -----------------------------------------------------------------
NETSH_TUNED = {"ecncapability": "disabled", "autotuninglevel": "normal", "rss": "enabled"}
NETSH_STOCK = {"ecncapability": "default", "autotuninglevel": "normal", "rss": "enabled"}


def netsh_get_global():
    if DRY_RUN:
        return SIM.get("netsh", dict(NETSH_STOCK))
    rc, out, _ = run_cmd(["netsh", "int", "tcp", "show", "global"])
    res = {}
    for line in out.splitlines():
        low = line.lower()
        if "ecn" in low and ":" in line:
            res["ecncapability"] = line.split(":")[-1].strip().lower()
        elif "auto-tuning" in low and ":" in line:
            res["autotuninglevel"] = line.split(":")[-1].strip().lower()
        elif "receive-side scaling" in low and ":" in line:
            res["rss"] = line.split(":")[-1].strip().lower()
    return res


def netsh_set_global(values):
    if DRY_RUN:
        SIM.set("netsh", dict(values))
        return True
    ok = True
    for k, v in values.items():
        rc, _, _ = run_cmd(["netsh", "int", "tcp", "set", "global", "%s=%s" % (k, v)])
        ok = ok and rc == 0
    if "heuristics" not in values:
        run_cmd(["netsh", "int", "tcp", "set", "heuristics", "disabled" if values is NETSH_TUNED else "enabled"])
    return ok


# ---- timer resolution ------------------------------------------------------
class TimerResolution:
    """NtSetTimerResolution wrapper. The request lives as long as the process."""
    def __init__(self):
        self.active = False
        self.current_100ns = None

    def set(self, on):
        if DRY_RUN and not IS_WIN:
            self.active = on
            return True
        try:
            ntdll = ctypes.WinDLL("ntdll")
            cur = ctypes.c_ulong()
            ntdll.NtSetTimerResolution(ctypes.c_ulong(5000), ctypes.c_bool(bool(on)), ctypes.byref(cur))
            self.current_100ns = cur.value
            self.active = bool(on)
            return True
        except Exception as e:
            log("timer resolution: %s" % e)
            return False


TIMER = TimerResolution()


def mouse_apply_flat():
    """SPI_SETMOUSE with acceleration off, immediate effect."""
    if not IS_WIN or DRY_RUN:
        return
    try:
        arr = (ctypes.c_int * 3)(0, 0, 0)
        ctypes.windll.user32.SystemParametersInfoW(0x0004, 0, arr, 0x01 | 0x02)
    except Exception as e:
        log("SPI_SETMOUSE: %s" % e)


# ---- nvidia-smi ------------------------------------------------------------
NVSMI_FIELDS = ["name", "driver_version", "temperature.gpu", "utilization.gpu", "clocks.gr",
                "clocks.mem", "clocks.max.gr", "power.draw", "power.limit", "power.default_limit",
                "power.min_limit", "power.max_limit", "memory.used", "memory.total"]


def find_nvidia_smi():
    if not IS_WIN:
        return shutil.which("nvidia-smi")
    for p in (shutil.which("nvidia-smi"),
              r"C:\Windows\System32\nvidia-smi.exe",
              r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
        if p and os.path.exists(p):
            return p
    return None


NVSMI = find_nvidia_smi()


def _num(s):
    try:
        return float(re.sub(r"[^0-9.\-]", "", s))
    except ValueError:
        return None


class GpuState:
    """One nvidia-smi query, cached per call."""
    def __init__(self):
        self.ok = False
        self.name = None
        self.driver = None
        self.temp = None
        self.util = None
        self.clock = None
        self.mem_clock = None
        self.max_clock = None
        self.power = None
        self.power_limit = None
        self.power_default = None
        self.power_min = None
        self.power_max = None
        self.vram_used = None
        self.vram_total = None
        self.locked = False

    def to_dict(self):
        return dict(self.__dict__)


def query_gpu():
    g = GpuState()
    if DEMO:
        return demo_gpu_state()
    if not NVSMI:
        return g
    rc, out, _ = run_cmd([NVSMI, "--query-gpu=" + ",".join(NVSMI_FIELDS), "--format=csv,noheader,nounits"], 10)
    if rc != 0 or not out.strip():
        return g
    parts = [p.strip() for p in out.strip().splitlines()[0].split(",")]
    if len(parts) < len(NVSMI_FIELDS):
        return g
    g.ok = True
    g.name, g.driver = parts[0], parts[1]
    g.temp, g.util, g.clock, g.mem_clock, g.max_clock = [_num(x) for x in parts[2:7]]
    g.power, g.power_limit, g.power_default, g.power_min, g.power_max = [_num(x) for x in parts[7:12]]
    g.vram_used, g.vram_total = _num(parts[12]), _num(parts[13])
    g.locked = bool(read_json(SETTINGS_FILE, {}).get("gpu_locked", False))
    return g


def gpu_set_power_limit(watts):
    if DRY_RUN:
        SIM.set("gpu:pl", watts)
        return True, "simulated"
    rc, out, err = run_cmd([NVSMI, "-pl", str(int(watts))], 15)
    return rc == 0, (out or err).strip()


def gpu_lock_clocks(on, max_clock=None):
    st = read_json(SETTINGS_FILE, {})
    st["gpu_locked"] = bool(on)
    write_json(SETTINGS_FILE, st)
    if DRY_RUN:
        return True, "simulated"
    if on:
        if not max_clock:
            return False, "max clock unknown"
        rc, out, err = run_cmd([NVSMI, "-lgc", "%d,%d" % (int(max_clock), int(max_clock))], 15)
    else:
        rc, out, err = run_cmd([NVSMI, "-rgc"], 15)
    return rc == 0, (out or err).strip()


def find_afterburner():
    st = read_json(SETTINGS_FILE, {})
    cands = [st.get("afterburner_path", "")]
    if IS_WIN:
        cands += [r"C:\Program Files (x86)\MSI Afterburner\MSIAfterburner.exe",
                  r"C:\Program Files\MSI Afterburner\MSIAfterburner.exe"]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def afterburner_apply_profile(n):
    exe = find_afterburner()
    if not exe:
        return False, tr("gpu.ab_missing")
    if DRY_RUN:
        SIM.set("gpu:ab_profile", n)
        return True, "simulated"
    try:
        subprocess.Popen([exe, "-Profile%d" % n], creationflags=CREATE_NO_WINDOW)
        return True, "ok"
    except OSError as e:
        return False, str(e)


def find_xtu():
    st = read_json(SETTINGS_FILE, {})
    cands = [st.get("xtu_path", "")]
    if IS_WIN:
        cands += [r"C:\Program Files (x86)\Intel\Intel(R) Extreme Tuning Utility\Client\XtuService.exe",
                  r"C:\Program Files\Intel\Intel(R) Extreme Tuning Utility\Client\XtuService.exe",
                  r"C:\Program Files (x86)\Intel\Intel(R) Extreme Tuning Utility\Client\XTU.exe",
                  r"C:\Program Files\Intel\Intel(R) Extreme Tuning Utility\Client\XTU.exe"]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def find_presentmon():
    st = read_json(SETTINGS_FILE, {})
    cands = [st.get("presentmon_path", "")]
    try:
        for f in os.listdir(DATA_DIR):
            if f.lower().startswith("presentmon") and f.lower().endswith(".exe"):
                cands.append(os.path.join(DATA_DIR, f))
    except OSError:
        pass
    cands.append(shutil.which("PresentMon") or "")
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


# ---- hardware detection ----------------------------------------------------
def is_mobile_cpu(cpu_name):
    """H / HX / U / P suffixes are laptop parts (i7-13620H, i9-13980HX, Ultra 9 185H)."""
    n = (cpu_name or "").upper()
    m = re.search(r"I[3579]-\d{4,5}([A-Z]{0,3})", n) or re.search(r"ULTRA\s?[579]\s?\d{3}([A-Z]{0,3})", n)
    if not m:
        return False
    suffix = m.group(1)
    return any(c in suffix for c in "HUP")


def is_laptop(cpu_name):
    if DEMO:
        return False
    if is_mobile_cpu(cpu_name):
        return True
    if psutil:
        try:
            return psutil.sensors_battery() is not None
        except Exception:
            return False
    return False


def intel_generation(cpu_name):
    """Returns a key used by the CPU guidance: '13_14', '12', 'ultra', 'old', 'mobile', 'unknown', 'amd'."""
    n = (cpu_name or "").lower()
    if "amd" in n or "ryzen" in n:
        return "amd"
    if is_mobile_cpu(cpu_name):
        return "mobile"
    if "core ultra" in n or "ultra 9" in n or "ultra 7" in n or "ultra 5" in n:
        return "ultra"
    m = re.search(r"i[3579]-(\d{4,5})", n)
    if m:
        num = m.group(1)
        gen = int(num[:2]) if len(num) == 5 else int(num[:1])
        if gen in (13, 14):
            return "13_14"
        if gen == 12:
            return "12"
        if gen <= 11:
            return "old"
    return "unknown"


def detect_hardware():
    hw = {"scanned_at": datetime.now().isoformat(timespec="seconds"),
          "cpu": platform.processor() or "unknown", "cores": os.cpu_count() or 0, "threads": os.cpu_count() or 0,
          "cpu_mhz": None, "ram_gb": None, "ram_speed": None, "ram_rated": None, "ram_sticks": 0,
          "board": None, "bios": None, "os": "%s %s" % (platform.system(), platform.release()),
          "os_build": platform.version(), "refresh_hz": None, "gpu": None, "gpu_driver": None,
          "startup_apps": None, "anticheat": [], "gen": "unknown"}
    if DEMO:
        return demo_hardware()
    if psutil:
        try:
            hw["ram_gb"] = round(psutil.virtual_memory().total / (1024 ** 3), 1)
            hw["cores"] = psutil.cpu_count(logical=False) or hw["cores"]
            hw["threads"] = psutil.cpu_count(logical=True) or hw["threads"]
            f = psutil.cpu_freq()
            if f:
                hw["cpu_mhz"] = int(f.max or f.current or 0) or None
        except Exception as e:
            log("psutil hw: %s" % e)
    if IS_WIN:
        cpu = powershell_json("Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed | ConvertTo-Json")
        if isinstance(cpu, list):
            cpu = cpu[0]
        if cpu:
            hw["cpu"] = (cpu.get("Name") or hw["cpu"]).strip()
            hw["cores"] = cpu.get("NumberOfCores") or hw["cores"]
            hw["threads"] = cpu.get("NumberOfLogicalProcessors") or hw["threads"]
            hw["cpu_mhz"] = cpu.get("MaxClockSpeed") or hw["cpu_mhz"]
        mem = powershell_json("Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity,Speed,ConfiguredClockSpeed,Manufacturer,PartNumber | ConvertTo-Json")
        if isinstance(mem, dict):
            mem = [mem]
        if mem:
            hw["ram_sticks"] = len(mem)
            speeds = [m.get("ConfiguredClockSpeed") for m in mem if m.get("ConfiguredClockSpeed")]
            rated = [m.get("Speed") for m in mem if m.get("Speed")]
            hw["ram_speed"] = max(speeds) if speeds else None
            hw["ram_rated"] = max(rated) if rated else None
            hw["ram_part"] = (mem[0].get("PartNumber") or "").strip()
        board = powershell_json("Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer,Product | ConvertTo-Json")
        if board:
            hw["board"] = "%s %s" % (board.get("Manufacturer", ""), board.get("Product", ""))
        bios = powershell_json("Get-CimInstance Win32_BIOS | Select-Object SMBIOSBIOSVersion,ReleaseDate | ConvertTo-Json")
        if bios:
            hw["bios"] = str(bios.get("SMBIOSBIOSVersion", ""))
        osi = powershell_json("Get-CimInstance Win32_OperatingSystem | Select-Object Caption,BuildNumber | ConvertTo-Json")
        if osi:
            hw["os"] = osi.get("Caption", hw["os"])
            hw["os_build"] = str(osi.get("BuildNumber", ""))
        vid = powershell_json("Get-CimInstance Win32_VideoController | Select-Object Name,CurrentRefreshRate | ConvertTo-Json")
        if isinstance(vid, dict):
            vid = [vid]
        if vid:
            rates = [v.get("CurrentRefreshRate") for v in vid if v.get("CurrentRefreshRate")]
            hw["refresh_hz"] = max(rates) if rates else None
        su = powershell_json("(Get-CimInstance Win32_StartupCommand | Measure-Object).Count")
        if isinstance(su, int):
            hw["startup_apps"] = su
    g = query_gpu()
    if g.ok:
        hw["gpu"] = g.name
        hw["gpu_driver"] = g.driver
        hw["gpu_max_clock"] = g.max_clock
        hw["gpu_power_default"] = g.power_default
        hw["gpu_power_max"] = g.power_max
    hw["anticheat"] = detect_anticheat()
    hw["gen"] = intel_generation(hw["cpu"])
    hw["laptop"] = is_laptop(hw["cpu"])
    return hw


ANTICHEAT_SERVICES = {"faceit": "FACEIT", "vgc": "Vanguard", "vgk": "Vanguard",
                      "easyanticheat": "EasyAntiCheat", "easyanticheat_eos": "EasyAntiCheat",
                      "beservice": "BattlEye"}


def detect_anticheat():
    if DEMO:
        return ["FACEIT", "Vanguard"]
    if not IS_WIN or not psutil:
        return []
    found = set()
    try:
        for s in psutil.win_service_iter():
            n = s.name().lower()
            if n in ANTICHEAT_SERVICES:
                found.add(ANTICHEAT_SERVICES[n])
    except Exception as e:
        log("service scan: %s" % e)
    return sorted(found)


def is_win11(hw):
    try:
        return int(hw.get("os_build") or 0) >= 22000 or "11" in (hw.get("os") or "")
    except ValueError:
        return "11" in (hw.get("os") or "")


def top_processes(n=12):
    if not psutil:
        return []
    procs = []
    for p in iter_procs(["pid", "name", "cpu_percent", "memory_info"]):
        try:
            info = p.info
            if not info["name"] or info["pid"] in (0, 4, os.getpid()):
                continue
            mem = info["memory_info"].rss / (1024 * 1024) if info["memory_info"] else 0
            procs.append((info["name"], info["pid"], info["cpu_percent"] or 0.0, mem))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(key=lambda x: (x[2] * 50 + x[3]), reverse=True)
    return procs[:n]


def kill_process(pid):
    try:
        psutil.Process(pid).terminate()
        return True
    except Exception as e:
        log("kill %s: %s" % (pid, e))
        return False


# ---- live sensors ----------------------------------------------------------
def sample_sensors():
    s = {"t": time.time(), "cpu": None, "ram": None, "gpu_util": None, "gpu_temp": None,
         "gpu_clock": None, "gpu_mem_clock": None, "gpu_power": None, "gpu_power_limit": None,
         "vram_used": None, "vram_total": None, "cpu_temp": None}
    if psutil:
        try:
            s["cpu"] = psutil.cpu_percent(interval=None)
            s["ram"] = psutil.virtual_memory().percent
        except Exception:
            pass
    g = query_gpu()
    if g.ok:
        s.update({"gpu_util": g.util, "gpu_temp": g.temp, "gpu_clock": g.clock, "gpu_mem_clock": g.mem_clock,
                  "gpu_power": g.power, "gpu_power_limit": g.power_limit,
                  "vram_used": g.vram_used, "vram_total": g.vram_total})
    if DEMO:
        s["cpu"] = 38 + 25 * abs(math.sin(time.time() / 3.0))
        s["ram"] = 46.0
    return s


# ---- demo data -------------------------------------------------------------
_DEMO_T0 = time.time()


def demo_hardware():
    return {"scanned_at": datetime.now().isoformat(timespec="seconds"),
            "cpu": "Intel(R) Core(TM) i7-14700K", "cores": 20, "threads": 28, "cpu_mhz": 5600,
            "ram_gb": 32.0, "ram_speed": 4800, "ram_rated": 6000, "ram_sticks": 2, "ram_part": "F5-6000J3040G16G",
            "board": "ASUS TUF GAMING Z790-PLUS WIFI", "bios": "1801", "os": "Microsoft Windows 11 Pro",
            "os_build": "26100", "refresh_hz": 240, "gpu": "NVIDIA GeForce RTX 4070", "gpu_driver": "581.15",
            "gpu_max_clock": 2610, "gpu_power_default": 200, "gpu_power_max": 220, "startup_apps": 14,
            "anticheat": ["FACEIT", "Vanguard"], "gen": "13_14", "laptop": False}


def demo_gpu_state():
    g = GpuState()
    t = time.time() - _DEMO_T0
    g.ok = True
    g.name, g.driver = "NVIDIA GeForce RTX 4070", "581.15"
    g.util = 62 + 30 * abs(math.sin(t / 4.0))
    g.temp = 61 + 8 * abs(math.sin(t / 9.0))
    g.clock = 2400 + 200 * abs(math.sin(t / 5.0))
    g.mem_clock = 10501
    g.max_clock = 2610
    g.power = 140 + 55 * abs(math.sin(t / 4.0))
    g.power_limit = SIM.get("gpu:pl", 200)
    g.power_default, g.power_min, g.power_max = 200, 100, 220
    g.vram_used, g.vram_total = 5200 + 800 * abs(math.sin(t / 7.0)), 12282
    g.locked = bool(read_json(SETTINGS_FILE, {}).get("gpu_locked", False))
    return g


def demo_frametimes(seconds=60, base_fps=310, stutter_rate=0.0004, seed=7):
    import random
    rnd = random.Random(seed)
    frames = []
    t = 0.0
    base = 1000.0 / base_fps
    while t < seconds * 1000.0:
        ft = base * (1.0 + rnd.gauss(0, 0.12))
        if rnd.random() < stutter_rate:
            ft *= rnd.uniform(2.5, 5.0)
        ft = max(0.8, ft)
        frames.append(round(ft, 3))
        t += ft
    return frames


def demo_sensor_track(seconds=60, gpu_util=68, cpu=71):
    import random
    rnd = random.Random(3)
    out = []
    for i in range(seconds):
        out.append({"t": i, "cpu": cpu + rnd.uniform(-6, 6), "ram": 47, "gpu_util": gpu_util + rnd.uniform(-8, 8),
                    "gpu_temp": 66 + i * 0.12 + rnd.uniform(-1, 1), "gpu_clock": 2505 + rnd.uniform(-40, 40),
                    "gpu_mem_clock": 10501, "gpu_power": 168 + rnd.uniform(-10, 10), "gpu_power_limit": 200,
                    "vram_used": 5600, "vram_total": 12282, "cpu_temp": None})
    return out


# ---------------------------------------------------------------------------
# Deep probes (full scan, stress telemetry, cleaner): Windows performance
# counters, displays, Windows power mode, services, startup entries, installed
# programs, game libraries, network, storage. Read-only, plain data, never raise.
# ---------------------------------------------------------------------------
SCAN_FILE = os.path.join(DATA_DIR, "scan.json")
STRESS_FILE = os.path.join(DATA_DIR, "stress.json")
CLEAN_LOG_FILE = os.path.join(DATA_DIR, "clean_log.json")
REG_EXPAND_SZ = 2
REG_BINARY = 3
LIVE_WIN = IS_WIN and not DEMO          # probes read the real machine (dry run reads too, it only never writes)


def as_list(x):
    if x is None:
        return []
    if isinstance(x, list):
        return x
    return [x]


def ps_json(script, timeout=60):
    """PowerShell -> JSON. UTF-8 output so device names with accents survive, errors silenced so one
    missing cmdlet does not kill the whole query."""
    if not LIVE_WIN:
        return None
    full = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';"
            "$ErrorActionPreference='SilentlyContinue';" + script)
    rc, out, err = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", full], timeout)
    out = (out or "").strip().lstrip("\ufeff")
    if not out:
        if (err or "").strip():
            log("ps_json: %s" % err.strip()[:300])
        return None
    for start in (0, out.find("{"), out.find("[")):
        if start < 0:
            continue
        try:
            return json.loads(out[start:])
        except ValueError:
            continue
    log("ps_json: unparsable output %r" % out[:200])
    return None


def reg_real_read(hive, path, name):
    """The real registry value even in dry run (read-only). Returns (exists, value, type)."""
    if not IS_WIN:
        return False, None, None
    try:
        with winreg.OpenKey(_hive(hive), path, 0, winreg.KEY_READ) as k:
            v, t = winreg.QueryValueEx(k, name)
            return True, v, t
    except OSError:
        return False, None, None


def reg_real_subkeys(hive, path):
    if not IS_WIN:
        return []
    out = []
    try:
        with winreg.OpenKey(_hive(hive), path, 0, winreg.KEY_READ) as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumKey(k, i))
                    i += 1
                except OSError:
                    break
    except OSError:
        pass
    return out


def reg_values(hive, path):
    """All values of a key as [(name, value, type)], real registry, read-only."""
    if not IS_WIN:
        return []
    out = []
    try:
        with winreg.OpenKey(_hive(hive), path, 0, winreg.KEY_READ) as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumValue(k, i))
                    i += 1
                except OSError:
                    break
    except OSError:
        pass
    return out


def reg_key_exists(hive, path):
    if not IS_WIN:
        return False
    try:
        with winreg.OpenKey(_hive(hive), path, 0, winreg.KEY_READ):
            return True
    except OSError:
        return False


def reg_write_bin(hive, path, name, data):
    """REG_BINARY write. The dry-run store keeps a list of ints (JSON cannot hold bytes)."""
    if DRY_RUN:
        SIM.set("reg:%s\\%s\\%s" % (hive, path, name), {"v": list(bytes(data)), "t": REG_BINARY})
        return
    with winreg.CreateKeyEx(_hive(hive), path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, REG_BINARY, bytes(data))


def reg_read_bin(hive, path, name):
    ok, v, t = reg_read(hive, path, name)
    if not ok or v is None:
        return None
    if isinstance(v, list):
        return bytes(v)
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    return None


def open_target(target):
    """Opens a URL, an ms-settings: page, a folder or a program the way Explorer would."""
    if not target:
        return False
    try:
        if IS_WIN:
            os.startfile(target)
        else:
            subprocess.Popen(["xdg-open", target])
        return True
    except Exception as e:
        log("open %s: %s" % (target, e))
        return False


def launch_appid(appid):
    """Start-menu app by its AppUserModelID (OEM control centers are Store apps)."""
    if not IS_WIN or not appid:
        return False
    try:
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + appid], creationflags=CREATE_NO_WINDOW)
        return True
    except OSError as e:
        log("launch %s: %s" % (appid, e))
        return False


def show_in_explorer(path):
    if not path:
        return
    try:
        if IS_WIN:
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)], creationflags=CREATE_NO_WINDOW)
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path) or path])
    except OSError as e:
        log("explorer %s: %s" % (path, e))


# ---- performance counters (pdh.dll) ------------------------------------------
class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


PERF_PATHS = {
    "perf": r"\Processor Information(_Total)\% Processor Performance",
    "freq": r"\Processor Information(_Total)\Processor Frequency",
    "limit": r"\Processor Information(_Total)\% Performance Limit",
    "limit_flags": r"\Processor Information(_Total)\Performance Limit Flags",
    "util": r"\Processor Information(_Total)\% Processor Utility",
    "dpc": r"\Processor Information(_Total)\% DPC Time",
    "irq": r"\Processor Information(_Total)\% Interrupt Time",
    "core_perf": r"\Processor Information(*)\% Processor Performance",
    "core_freq": r"\Processor Information(*)\Processor Frequency",
    "tz_hp": r"\Thermal Zone Information(*)\High Precision Temperature",
    "tz_k": r"\Thermal Zone Information(*)\Temperature",
    "tz_passive": r"\Thermal Zone Information(*)\% Passive Limit",
}


class PdhQuery:
    """Windows performance counters. Added by their ENGLISH names (PdhAddEnglishCounterW), so a PT-BR
    Windows works the same. Wildcard paths return {instance: value}. Rate counters need two collects;
    the first one happens here, so call collect() about a second later."""
    FMT = 0x00000200 | 0x00008000        # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
    MORE_DATA = 0x800007D2

    def __init__(self, paths=None):
        self.ok = False
        self.counters = {}
        self.hq = None
        self.pdh = None
        if not LIVE_WIN:
            return
        try:
            pdh = ctypes.WinDLL("pdh")
            for fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterValue",
                       "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):
                getattr(pdh, fn).restype = ctypes.c_uint32
            self.pdh = pdh
            hq = ctypes.c_void_p()
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(hq)) != 0:
                return
            self.hq = hq
            for key, path in (paths or PERF_PATHS).items():
                hc = ctypes.c_void_p()
                st = pdh.PdhAddEnglishCounterW(hq, ctypes.c_wchar_p(path), None, ctypes.byref(hc))
                if st == 0:
                    self.counters[key] = (hc, "(*)" in path)
                else:
                    log("pdh add %s: 0x%08X" % (path, st))
            pdh.PdhCollectQueryData(hq)
            self.ok = bool(self.counters)
        except Exception as e:
            log("pdh init: %r" % e)

    def collect(self):
        res = {}
        if not self.ok:
            return res
        try:
            self.pdh.PdhCollectQueryData(self.hq)
        except Exception as e:
            log("pdh collect: %r" % e)
            return res
        for key, (hc, multi) in self.counters.items():
            try:
                if not multi:
                    v = _PdhValue()
                    if self.pdh.PdhGetFormattedCounterValue(hc, self.FMT, None, ctypes.byref(v)) == 0 and v.CStatus in (0, 1):
                        res[key] = v.doubleValue
                    continue
                size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
                st = self.pdh.PdhGetFormattedCounterArrayW(hc, self.FMT, ctypes.byref(size), ctypes.byref(count), None)
                if st != self.MORE_DATA or not size.value:
                    continue
                buf = (ctypes.c_byte * (size.value + 16))()
                st = self.pdh.PdhGetFormattedCounterArrayW(hc, self.FMT, ctypes.byref(size), ctypes.byref(count), buf)
                if st != 0:
                    continue
                items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
                d = {}
                for i in range(count.value):
                    it = items[i]
                    if it.FmtValue.CStatus in (0, 1) and it.szName:
                        d[it.szName] = it.FmtValue.doubleValue
                res[key] = d
            except Exception as e:
                log("pdh read %s: %r" % (key, e))
        return res

    def close(self):
        if self.hq is not None and self.pdh is not None:
            try:
                self.pdh.PdhCloseQuery(self.hq)
            except Exception:
                pass
        self.hq = None
        self.ok = False


def perf_digest(raw):
    """Turns raw counters into effective clocks (what Task Manager calls Speed), the firmware performance
    limit, DPC/interrupt time and ACPI thermal zones."""
    out = {}
    perf, freq = raw.get("perf"), raw.get("freq")
    if perf is not None and freq:
        out["cpu_eff_mhz"] = int(round(freq * perf / 100.0))
    cp, cf = raw.get("core_perf") or {}, raw.get("core_freq") or {}
    cores = []
    for inst, p in cp.items():
        if "_Total" in inst:
            continue
        f = cf.get(inst) or freq
        if f:
            cores.append((f, f * p / 100.0))
    if cores:
        nominal_max = max(f for f, _ in cores)
        pc = [e for f, e in cores if f >= nominal_max - 1]
        out["cpu_eff_max_mhz"] = int(round(max(e for _, e in cores)))
        out["cpu_eff_p_mhz"] = int(round(sum(pc) / len(pc)))
        out["p_cores"] = len(pc)
    if raw.get("limit") is not None:
        out["cpu_limit_pct"] = round(raw["limit"], 1)
    if raw.get("limit_flags") is not None:
        out["cpu_limit_flags"] = int(raw["limit_flags"])
    if raw.get("util") is not None:
        out["cpu_util"] = round(raw["util"], 1)
    if raw.get("dpc") is not None:
        out["dpc_pct"] = round(raw["dpc"], 2)
    if raw.get("irq") is not None:
        out["irq_pct"] = round(raw["irq"], 2)
    temps = {}
    for name, v in (raw.get("tz_hp") or {}).items():
        c = v / 10.0 - 273.15
        if -20.0 < c < 130.0:
            temps[name] = round(c, 1)
    if not temps:
        for name, v in (raw.get("tz_k") or {}).items():
            c = v - 273.15
            if -20.0 < c < 130.0:
                temps[name] = round(c, 1)
    if temps:
        out["tz"] = temps
        out["tz_max_c"] = max(temps.values())
    pas = raw.get("tz_passive") or {}
    if pas:
        out["tz_passive_min"] = round(min(pas.values()), 1)
    return out


# ---- displays (EnumDisplaySettings / ChangeDisplaySettingsEx) ---------------------
class _DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", ctypes.c_uint16 * 32), ("dmSpecVersion", ctypes.c_uint16),
                ("dmDriverVersion", ctypes.c_uint16), ("dmSize", ctypes.c_uint16), ("dmDriverExtra", ctypes.c_uint16),
                ("dmFields", ctypes.c_uint32), ("dmPositionX", ctypes.c_int32), ("dmPositionY", ctypes.c_int32),
                ("dmDisplayOrientation", ctypes.c_uint32), ("dmDisplayFixedOutput", ctypes.c_uint32),
                ("dmColor", ctypes.c_int16), ("dmDuplex", ctypes.c_int16), ("dmYResolution", ctypes.c_int16),
                ("dmTTOption", ctypes.c_int16), ("dmCollate", ctypes.c_int16), ("dmFormName", ctypes.c_uint16 * 32),
                ("dmLogPixels", ctypes.c_uint16), ("dmBitsPerPel", ctypes.c_uint32), ("dmPelsWidth", ctypes.c_uint32),
                ("dmPelsHeight", ctypes.c_uint32), ("dmDisplayFlags", ctypes.c_uint32), ("dmDisplayFrequency", ctypes.c_uint32),
                ("dmICMMethod", ctypes.c_uint32), ("dmICMIntent", ctypes.c_uint32), ("dmMediaType", ctypes.c_uint32),
                ("dmDitherType", ctypes.c_uint32), ("dmReserved1", ctypes.c_uint32), ("dmReserved2", ctypes.c_uint32),
                ("dmPanningWidth", ctypes.c_uint32), ("dmPanningHeight", ctypes.c_uint32)]


class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("DeviceName", ctypes.c_uint16 * 32), ("DeviceString", ctypes.c_uint16 * 128),
                ("StateFlags", ctypes.c_uint32), ("DeviceID", ctypes.c_uint16 * 128), ("DeviceKey", ctypes.c_uint16 * 128)]


def _wstr(arr):
    """uint16 array (fixed-size WCHAR buffer) -> str. uint16 keeps the struct sizes right on any OS."""
    chars = []
    for c in arr:
        if c == 0:
            break
        chars.append(chr(c))
    return "".join(chars)


DEMO_DISPLAY = r"\\.\DISPLAY1"


def display_info():
    """Attached displays: current mode and every refresh rate available at that resolution."""
    if DEMO:
        return [{"device": DEMO_DISPLAY, "name": "Generic PnP Monitor", "adapter": "NVIDIA GeForce RTX 4070",
                 "width": 2560, "height": 1440, "hz": int(SIM.get("hz:%s" % DEMO_DISPLAY, 144)), "max_hz": 240,
                 "rates": [60, 100, 120, 144, 165, 240], "primary": True}]
    if not IS_WIN:
        return []
    out = []
    try:
        u32 = ctypes.windll.user32
        for i in range(16):
            dd = _DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not u32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            if not dd.StateFlags & 0x1:            # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
                continue
            dev = _wstr(dd.DeviceName)
            cur = _DEVMODEW()
            cur.dmSize = ctypes.sizeof(cur)
            if not u32.EnumDisplaySettingsW(dev, -1, ctypes.byref(cur)):     # ENUM_CURRENT_SETTINGS
                continue
            rates = set()
            for j in range(4000):
                m = _DEVMODEW()
                m.dmSize = ctypes.sizeof(m)
                if not u32.EnumDisplaySettingsW(dev, j, ctypes.byref(m)):
                    break
                if (m.dmPelsWidth, m.dmPelsHeight) == (cur.dmPelsWidth, cur.dmPelsHeight) and m.dmDisplayFrequency > 1:
                    rates.add(int(m.dmDisplayFrequency))
            mon = _DISPLAY_DEVICEW()
            mon.cb = ctypes.sizeof(mon)
            name = _wstr(dd.DeviceString)
            if u32.EnumDisplayDevicesW(dev, 0, ctypes.byref(mon), 0):
                name = _wstr(mon.DeviceString) or name
            hz = int(cur.dmDisplayFrequency)
            if DRY_RUN and SIM.get("hz:%s" % dev):
                hz = int(SIM.get("hz:%s" % dev))
            out.append({"device": dev, "name": name, "adapter": _wstr(dd.DeviceString),
                        "width": int(cur.dmPelsWidth), "height": int(cur.dmPelsHeight), "hz": hz,
                        "max_hz": max(rates) if rates else hz, "rates": sorted(rates),
                        "primary": bool(dd.StateFlags & 0x4)})
    except Exception as e:
        log("display_info: %r" % e)
    return out


def display_set_hz(device, hz):
    """Changes only the refresh rate of one display, keeping its resolution. Tested with CDS_TEST first."""
    if DRY_RUN:
        SIM.set("hz:%s" % device, int(hz))
        return True, "simulated"
    try:
        u32 = ctypes.windll.user32
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not u32.EnumDisplaySettingsW(device, -1, ctypes.byref(dm)):
            return False, "EnumDisplaySettings failed"
        dm.dmDisplayFrequency = int(hz)
        dm.dmFields = 0x00400000 | 0x00080000 | 0x00100000       # DM_DISPLAYFREQUENCY | DM_PELSWIDTH | DM_PELSHEIGHT
        rc = u32.ChangeDisplaySettingsExW(device, ctypes.byref(dm), None, 0x2, None)       # CDS_TEST
        if rc != 0:
            return False, "mode rejected by the driver (%d)" % rc
        rc = u32.ChangeDisplaySettingsExW(device, ctypes.byref(dm), None, 0x1, None)       # CDS_UPDATEREGISTRY
        return rc == 0, "ok" if rc == 0 else "ChangeDisplaySettingsEx returned %d" % rc
    except Exception as e:
        return False, str(e)


# ---- Windows 11 power mode (Settings > System > Power > Power mode) --------------
POWER_OVERLAY = {"efficiency": "961cc777-2547-4f9d-8174-7d86181b8a7a",
                 "balanced": "00000000-0000-0000-0000-000000000000",
                 "performance": "ded574b5-45a0-4f42-8737-46345c09c238"}


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(s):
    import uuid
    return _GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


def _guid_str(g):
    import uuid
    return str(uuid.UUID(bytes_le=bytes(g)))


def power_overlay_get():
    """'performance' | 'balanced' | 'efficiency' | other GUID | None."""
    if DRY_RUN:
        return SIM.get("pc:overlay", "balanced")
    try:
        pp = ctypes.WinDLL("powrprof")
        g = _GUID()
        for fn in ("PowerGetActualOverlayScheme", "PowerGetEffectiveOverlayScheme"):
            f = getattr(pp, fn, None)
            if f is not None and f(ctypes.byref(g)) == 0:
                s = _guid_str(g)
                for k, v in POWER_OVERLAY.items():
                    if v == s:
                        return k
                return s
    except Exception as e:
        log("power overlay get: %r" % e)
    return None


def power_overlay_set(key):
    if DRY_RUN:
        SIM.set("pc:overlay", key)
        return True
    try:
        pp = ctypes.WinDLL("powrprof")
        f = getattr(pp, "PowerSetActiveOverlayScheme", None)
        if f is None:
            return False
        return f(_guid(POWER_OVERLAY.get(key, key))) == 0
    except Exception as e:
        log("power overlay set: %r" % e)
        return False


def power_source():
    """{'on_ac': bool|None, 'battery': percent|None}. Desktops report on_ac True."""
    if DEMO:
        return {"on_ac": True, "battery": None}
    if psutil:
        try:
            b = psutil.sensors_battery()
            if b is None:
                return {"on_ac": True, "battery": None}
            return {"on_ac": bool(b.power_plugged) if b.power_plugged is not None else None, "battery": round(b.percent)}
        except Exception:
            pass
    return {"on_ac": None, "battery": None}


def uptime_days():
    if DEMO:
        return 9.3
    if psutil:
        try:
            return round((time.time() - psutil.boot_time()) / 86400.0, 1)
        except Exception:
            pass
    return None


def reboot_pending():
    if not LIVE_WIN:
        return []
    reasons = []
    if reg_key_exists("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending"):
        reasons.append("Component Based Servicing")
    if reg_key_exists("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"):
        reasons.append("Windows Update")
    return reasons


def hibernate_enabled():
    if DRY_RUN:
        return bool(SIM.get("pc:hibernate", True))
    ok, v, _ = reg_real_read("HKLM", r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled")
    if ok:
        return bool(v)
    return os.path.exists(os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "hiberfil.sys"))


def hiberfil_bytes():
    if DEMO:
        return 13 * 1024 ** 3 if SIM.get("pc:hibernate", True) else 0
    if not IS_WIN:
        return 0
    try:
        return os.stat(os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "hiberfil.sys")).st_size
    except OSError:
        return 0


def trim_enabled():
    """True when NTFS sends TRIM to SSDs (DisableDeleteNotify = 0). None if unknown."""
    if DRY_RUN:
        return bool(SIM.get("fs:trim", True))
    rc, out, _ = run_cmd(["fsutil", "behavior", "query", "DisableDeleteNotify"], 10)
    m = re.search(r"NTFS\s+DisableDeleteNotify\s*=\s*(\d)", out or "")
    if not m:
        m = re.search(r"DisableDeleteNotify\s*=\s*(\d)", out or "")
    return (m.group(1) == "0") if m else None


def trim_set(enabled):
    if DRY_RUN:
        SIM.set("fs:trim", bool(enabled))
        return True
    rc, _, _ = run_cmd(["fsutil", "behavior", "set", "DisableDeleteNotify", "0" if enabled else "1"], 15)
    return rc == 0


# ---- services ----------------------------------------------------------------
SC_START = {"automatic": "auto", "manual": "demand", "disabled": "disabled", "delayed": "delayed-auto"}


def service_info(name):
    """{'name','display','start','status','delayed'} or None when the service does not exist."""
    if DEMO:
        d = DEMO_SERVICES.get(name)
        if d is None:
            return None
        d = dict(d, name=name)
        sim = SIM.get("svc:%s" % name)
        if sim:
            d.update(sim)
        return d
    if not IS_WIN or not psutil:
        return None
    try:
        s = psutil.win_service_get(name).as_dict()
    except Exception:
        return None
    ok, v, _ = reg_real_read("HKLM", r"SYSTEM\CurrentControlSet\Services\%s" % name, "DelayedAutostart")
    d = {"name": name, "display": s.get("display_name") or name, "start": s.get("start_type"),
         "status": s.get("status"), "delayed": bool(ok and v), "pid": s.get("pid")}
    if DRY_RUN:
        sim = SIM.get("svc:%s" % name)
        if sim:
            d.update(sim)
    return d


def service_set(name, start=None, running=None):
    """start: automatic | delayed | manual | disabled. running: True starts it, False stops it."""
    if DRY_RUN:
        cur = service_info(name) or {}
        st = {"start": "automatic" if start == "delayed" else (start or cur.get("start")),
              "delayed": start == "delayed" if start else cur.get("delayed", False),
              "status": ("running" if running else "stopped") if running is not None else cur.get("status")}
        SIM.set("svc:%s" % name, st)
        return True, "simulated"
    ok, msgs = True, []
    if start:
        rc, out, err = run_cmd(["sc.exe", "config", name, "start=", SC_START.get(start, start)], 20)
        ok = ok and rc == 0
        if rc != 0:
            msgs.append((out or err).strip()[-160:])
    if running is True:
        rc, out, err = run_cmd(["sc.exe", "start", name], 30)
        if rc not in (0, 1056):              # 1056 = already running
            ok = False
            msgs.append((out or err).strip()[-160:])
    elif running is False:
        rc, out, err = run_cmd(["sc.exe", "stop", name], 30)
        if rc not in (0, 1062, 1052):        # not started / cannot accept stop
            msgs.append((out or err).strip()[-160:])
    return ok, "; ".join(m for m in msgs if m)


# ---- startup entries (the same approval flags Task Manager writes) -------------------
SA_BASE = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
STARTUP_RUN = [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run", "HKCU", SA_BASE + r"\Run"),
               ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "HKLM", SA_BASE.replace("Software", "SOFTWARE", 1) + r"\Run"),
               ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "HKLM", SA_BASE.replace("Software", "SOFTWARE", 1) + r"\Run32")]
UWP_STARTUP = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"


def _startup_folders():
    return [("HKCU", os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"), SA_BASE + r"\StartupFolder"),
            ("HKLM", os.path.expandvars(r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs\StartUp"),
             SA_BASE.replace("Software", "SOFTWARE", 1) + r"\StartupFolder")]


def exe_from_command(cmd):
    cmd = os.path.expandvars((cmd or "").strip())
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        return cmd[1:end] if end > 0 else cmd.strip('"')
    m = re.match(r"(.+?\.exe)\b", cmd, re.I)
    return m.group(1) if m else cmd.split(" ")[0]


def _approved_enabled(data):
    """StartupApproved value: first byte even (02/06) = enabled, odd (03/07) = disabled. Missing = enabled."""
    if not data:
        return True
    return (data[0] & 1) == 0


_SU_CACHE = {"t": 0.0, "v": None}          # startup list memo for fix-state checks (2 s)


def startup_entries():
    """Everything Windows launches at logon from Run keys, the Startup folders and Store app startup tasks."""
    if DEMO:
        out = []
        for e in DEMO_STARTUP:
            e = dict(e)
            sim = SIM.get("su:%s" % e["id"])
            if sim is not None:
                e["enabled"] = bool(sim)
            out.append(e)
        return out
    if not IS_WIN:
        return []
    out = []
    for hive, key, ahive, apath in STARTUP_RUN:
        for name, val, typ in reg_values(hive, key):
            if not name:
                continue
            data = reg_read_bin(ahive, apath, name) if DRY_RUN else None
            if not DRY_RUN or data is None:
                ok, v, _ = reg_real_read(ahive, apath, name)
                data = bytes(v) if ok and isinstance(v, (bytes, bytearray)) else data
            out.append({"id": "run:%s:%s:%s" % (hive, "32" if "WOW6432" in key else "64", name), "kind": "run",
                        "name": name, "command": str(val), "exe": exe_from_command(str(val)), "hive": hive,
                        "location": "%s\\%s" % (hive, key), "ahive": ahive, "apath": apath, "aname": name,
                        "enabled": _approved_enabled(data)})
    for hive, folder, apath in _startup_folders():
        try:
            files = [f for f in os.listdir(folder) if f.lower() != "desktop.ini"]
        except OSError:
            files = []
        for f in files:
            data = reg_read_bin(hive, apath, f) if DRY_RUN else None
            if not DRY_RUN or data is None:
                ok, v, _ = reg_real_read(hive, apath, f)
                data = bytes(v) if ok and isinstance(v, (bytes, bytearray)) else data
            out.append({"id": "folder:%s:%s" % (hive, f), "kind": "folder", "name": os.path.splitext(f)[0],
                        "command": os.path.join(folder, f), "exe": os.path.join(folder, f), "hive": hive,
                        "location": folder, "ahive": hive, "apath": apath, "aname": f, "enabled": _approved_enabled(data)})
    for pkg in reg_real_subkeys("HKCU", UWP_STARTUP):
        for task in reg_real_subkeys("HKCU", UWP_STARTUP + "\\" + pkg):
            p = UWP_STARTUP + "\\" + pkg + "\\" + task
            ok, st, _ = reg_real_read("HKCU", p, "State")
            if not ok:
                continue
            if DRY_RUN and SIM.get("uwp:%s" % p) is not None:
                st = SIM.get("uwp:%s" % p)
            nice = re.sub(r"_[a-z0-9]{13}$", "", pkg).split(".")[-1]
            out.append({"id": "uwp:%s:%s" % (pkg, task), "kind": "uwp", "name": nice, "command": pkg, "exe": "",
                        "hive": "HKCU", "location": "Store app", "upath": p, "state": st, "enabled": st in (2, 4, 5)})
    return out


def startup_set_enabled(entry, enabled):
    """Flips the approval flag exactly like Task Manager (Run/folder: 12-byte StartupApproved value,
    Store apps: State 2 enabled / 1 disabled by user)."""
    _SU_CACHE["v"] = None
    if DEMO:
        SIM.set("su:%s" % entry["id"], bool(enabled))
        return
    if entry["kind"] == "uwp":
        if DRY_RUN:
            SIM.set("uwp:%s" % entry["upath"], 2 if enabled else 1)
            return
        reg_write("HKCU", entry["upath"], "State", 2 if enabled else 1, REG_DWORD)
        return
    if enabled:
        data = bytes([2]) + bytes(11)
    else:
        ft = int((time.time() + 11644473600) * 10000000)          # FILETIME of now, like Task Manager
        data = bytes([3, 0, 0, 0]) + ft.to_bytes(8, "little")
    reg_write_bin(entry["ahive"], entry["apath"], entry["aname"], data)


def startup_raw_state(entry):
    if DEMO:
        return SIM.get("su:%s" % entry["id"])
    if entry["kind"] == "uwp":
        return entry.get("state")
    data = reg_read_bin(entry["ahive"], entry["apath"], entry["aname"]) if DRY_RUN else None
    if data is None:
        ok, v, _ = reg_real_read(entry["ahive"], entry["apath"], entry["aname"])
        data = bytes(v) if ok and isinstance(v, (bytes, bytearray)) else None
    return list(data) if data is not None else None


def startup_restore_raw(entry, raw):
    _SU_CACHE["v"] = None
    if DEMO:
        SIM.set("su:%s" % entry["id"], True if raw is None else bool(raw))
        return
    if entry["kind"] == "uwp":
        if DRY_RUN:
            SIM.set("uwp:%s" % entry["upath"], raw if raw is not None else 2)
        else:
            reg_write("HKCU", entry["upath"], "State", int(raw if raw is not None else 2), REG_DWORD)
        return
    if raw is None:
        if DRY_RUN:
            SIM.delete("reg:%s\\%s\\%s" % (entry["ahive"], entry["apath"], entry["aname"]))
        else:
            reg_delete(entry["ahive"], entry["apath"], entry["aname"])
    else:
        reg_write_bin(entry["ahive"], entry["apath"], entry["aname"], bytes(raw))


# Verdicts for known startup items: off = disable recommended, keep = needed (drivers, OEM, security), None = your call.
STARTUP_VERDICTS = [
    (r"securityhealth|windows ?defender|realtek|rtkaud|nahimic|dolby|synaptics|elan|etd|touchpad|igfx|intel|nvidia|nvbackend|"
     r"omen|hp ?command|hpsystem|hp ?hotkey|hotkey|armoury|vantage|legion|msi ?center|alienware|razer|synapse|logi|g ?hub|"
     r"corsair|icue|steelseries|wooting|vxe|audio|driver", "keep"),
    (r"spotify|epicgameslauncher|epic games|riot ?client|ea ?app|eadesktop|origin|ubisoft|uplay|battle\.?net|gog ?galaxy|"
     r"microsoftedgeautolaunch|edge.*autolaunch|msedge|opera.*assistant|browser ?assistant|adobe|acrobat|creative ?cloud|ccx|"
     r"itunes|skype|cortana|teams|zoom|grammarly|docker|anydesk|teamviewer|phone ?link|yourphone|ccleaner|utorrent|"
     r"qbittorrent", "off"),
]


def startup_verdict(entry):
    txt = "%s %s" % (entry.get("name", ""), entry.get("command", ""))
    for pat, verdict in STARTUP_VERDICTS:
        if re.search(pat, txt, re.I):
            return verdict
    return None


# ---- installed programs and Store apps -----------------------------------------
UNINSTALL_KEYS = [("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                  ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                  ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Uninstall")]

PROGRAM_VERDICTS = [
    (r"omen|hp system event|hp hotkey|nvidia|intel|realtek|dolby|synaptics|elan|steam|epic games|riot|faceit|battleye|"
     r"easyanticheat|visual c\+\+|\.net|directx|python|anaconda|git|microsoft edge|webview|windows|office|vulkan|physx", "keep"),
    (r"mcafee|norton|wildtangent|booking\.com|expressvpn|candy crush|hp jumpstart|hp connection optimizer|hp privacy settings|"
     r"hp documentation|hp system default|cyberlink|keeper|dropbox promotion|trial|weather|news|tiktok|instagram|"
     r"disney|prime video|solitaire|clipchamp|linkedin|facebook|messenger", "off"),
    (r"avast|avg |kaspersky|bitdefender|eset|malwarebytes|hp support assistant|hp wolf|hp sure|hp audio switch|hp quickdrop|"
     r"hp smart|myhp|onedrive|teams|skype|spotify|cortana|xbox|opera|ccleaner|driver booster|iobit|razer cortex", "maybe"),
]


def program_verdict(name):
    for pat, verdict in PROGRAM_VERDICTS:
        if re.search(pat, name or "", re.I):
            return verdict
    return None


def _fmt_install_date(v):
    s = str(v or "")
    if re.match(r"^\d{8}$", s):
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:])
    return s[:10]


def installed_programs():
    if DEMO:
        return [dict(p) for p in DEMO_PROGRAMS]
    if not IS_WIN:
        return []
    seen, out = set(), []
    for hive, base in UNINSTALL_KEYS:
        for sk in reg_real_subkeys(hive, base):
            vals = {n: v for n, v, t in reg_values(hive, base + "\\" + sk)}
            name = str(vals.get("DisplayName") or "").strip()
            if not name or vals.get("SystemComponent") == 1 or vals.get("ParentKeyName"):
                continue
            if str(vals.get("ReleaseType", "")).lower() in ("update", "hotfix", "security update", "service pack"):
                continue
            key = (name.lower(), str(vals.get("DisplayVersion", "")))
            if key in seen:
                continue
            seen.add(key)
            try:
                size_mb = round(int(vals.get("EstimatedSize") or 0) / 1024.0, 1)
            except (TypeError, ValueError):
                size_mb = 0.0
            out.append({"name": name, "publisher": str(vals.get("Publisher") or ""), "version": str(vals.get("DisplayVersion") or ""),
                        "size_mb": size_mb, "installed": _fmt_install_date(vals.get("InstallDate")),
                        "uninstall": str(vals.get("UninstallString") or ""), "quiet": str(vals.get("QuietUninstallString") or ""),
                        "location": str(vals.get("InstallLocation") or ""), "key": "%s\\%s\\%s" % (hive, base, sk),
                        "verdict": program_verdict(name)})
    out.sort(key=lambda p: p["name"].lower())
    return out


def uninstall_program(p):
    """Launches the program's own uninstaller (interactive). MSI GUIDs are switched from /I (repair) to /X."""
    cmd = p.get("uninstall") or ""
    if not cmd:
        return False, "no uninstall command"
    if DRY_RUN:
        return True, "simulated"
    m = re.search(r"msiexec(\.exe)?\s+/[IX]\s*(\{[0-9A-Fa-f-]+\})", cmd, re.I)
    if m:
        cmd = "MsiExec.exe /X%s" % m.group(2)
    try:
        subprocess.Popen(cmd, shell=True)
        return True, "ok"
    except OSError as e:
        return False, str(e)


APPX_NAMES = {"Disney.37853FC22B2CE": "Disney+", "BytedancePte.Ltd.TikTok": "TikTok", "Facebook.InstagramBeta": "Instagram",
              "AmazonVideo.PrimeVideo": "Prime Video", "Microsoft.BingNews": "Microsoft News", "Microsoft.BingWeather": "Weather", "Microsoft.GetHelp": "Get Help",
              "Microsoft.Getstarted": "Tips", "Microsoft.MicrosoftSolitaireCollection": "Solitaire Collection",
              "Microsoft.People": "People", "Microsoft.WindowsFeedbackHub": "Feedback Hub", "Clipchamp.Clipchamp": "Clipchamp",
              "Microsoft.Todos": "To Do", "Microsoft.PowerAutomateDesktop": "Power Automate", "Microsoft.MicrosoftOfficeHub": "Microsoft 365 (Office)",
              "SpotifyAB.SpotifyMusic": "Spotify", "Microsoft.549981C3F5F10": "Cortana", "Microsoft.YourPhone": "Phone Link",
              "MSTeams": "Microsoft Teams", "Microsoft.OutlookForWindows": "Outlook (new)", "AD2F1837.HPPrivacySettings": "HP Privacy Settings",
              "AD2F1837.HPJumpStarts": "HP JumpStarts", "AD2F1837.HPQuickDrop": "HP QuickDrop", "AD2F1837.myHP": "myHP",
              "AD2F1837.HPSupportAssistant": "HP Support Assistant", "AD2F1837.OMENCommandCenter": "OMEN Gaming Hub",
              "Microsoft.XboxGamingOverlay": "Xbox Game Bar", "Microsoft.GamingApp": "Xbox", "Microsoft.ZuneVideo": "Movies & TV",
              "Microsoft.MicrosoftStickyNotes": "Sticky Notes", "MicrosoftCorporationII.QuickAssist": "Quick Assist",
              "Microsoft.WindowsMaps": "Maps", "Microsoft.MixedReality.Portal": "Mixed Reality Portal", "Microsoft.SkypeApp": "Skype"}
APPX_VERDICTS = [
    (r"OMENCommandCenter|NVIDIA|Realtek|Dolby|Intel|WindowsStore|DesktopAppInstaller|WindowsTerminal|Calculator|Photos|"
     r"Paint|Notepad|ScreenSketch|SecHealth|Xbox\.TCUI|XboxIdentityProvider|GamingApp|StorePurchaseApp|HEIF|VP9|WebMedia|"
     r"WebpImage|AV1|HEVC|RawImage|Winget", "keep"),
    (r"BingNews|Getstarted|Solitaire|People|Clipchamp|549981C3F5F10|HPPrivacySettings|HPJumpStarts|Disney|TikTok|Instagram|"
     r"Facebook|AmazonVideo|PrimeVideo|CandyCrush|king\.com|LinkedIn|MixedReality|SkypeApp|Messenger|WindowsMaps", "off"),
    (r"BingWeather|GetHelp|FeedbackHub|Todos|PowerAutomate|OfficeHub|Spotify|YourPhone|MSTeams|OutlookForWindows|HPQuickDrop|"
     r"myHP|HPSupportAssistant|XboxGamingOverlay|ZuneVideo|ZuneMusic|QuickAssist|StickyNotes", "maybe"),
]


def appx_verdict(name):
    for pat, verdict in APPX_VERDICTS:
        if re.search(pat, name or "", re.I):
            return verdict
    return None


def appx_nice(name):
    if name in APPX_NAMES:
        return APPX_NAMES[name]
    head, _, base = name.partition(".")
    if not base or re.match(r"^[0-9A-F]{8,}$", base):
        base = head
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base)


def appx_packages():
    if DEMO:
        return [dict(p) for p in DEMO_APPX]
    data = ps_json("@(Get-AppxPackage | Where-Object { -not $_.IsFramework -and $_.SignatureKind -eq 'Store' } | "
                   "Select-Object Name, PackageFullName, Version, @{n='NonRemovable';e={[bool]$_.NonRemovable}}) | "
                   "ConvertTo-Json -Depth 3 -Compress", 90)
    out = []
    for p in as_list(data):
        if not isinstance(p, dict) or not p.get("Name"):
            continue
        out.append({"name": p["Name"], "nice": appx_nice(p["Name"]), "full": p.get("PackageFullName") or "",
                    "version": str(p.get("Version") or ""), "removable": not p.get("NonRemovable"),
                    "verdict": appx_verdict(p["Name"])})
    out.sort(key=lambda p: p["nice"].lower())
    return out


def remove_appx(pkg):
    if DRY_RUN:
        return True, "simulated"
    full = (pkg.get("full") or "").replace("'", "")
    if not full:
        return False, "no package name"
    rc, out, err = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "Remove-AppxPackage -Package '%s' -ErrorAction Stop; 'OK'" % full], 180)
    return "OK" in (out or ""), (err or out or "").strip()[-200:]


# ---- game libraries and per-app GPU preference -----------------------------------
GPU_PREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
KNOWN_GAME_EXES = {"730": r"game\bin\win64\cs2.exe", "570": r"game\bin\win64\dota2.exe",
                   "1422450": r"game\bin\win64\deadlock.exe", "440": "tf_win64.exe", "252490": "RustClient.exe",
                   "578080": r"TslGame\Binaries\Win64\TslGame.exe", "1172470": "r5apex.exe", "359550": "RainbowSix.exe",
                   "271590": "GTA5.exe", "1091500": r"bin\x64\Cyberpunk2077.exe", "1245620": r"Game\eldenring.exe"}
_HELPER_EXE = re.compile(r"(unins|uninst|setup|install|redist|vcredist|vc_redist|dxsetup|crash|report|launcher|helper|"
                         r"updater|update|easyanticheat|anticheat|eac|battleye|beservice|cef|webhelper|prereq|dotnet|"
                         r"directx|touchup|cleanup|editor|server|dedicated|sdk|tool|config|benchmark|x86)", re.I)


def _largest_exe(folder, depth=5):
    best, best_size = None, 0
    stack = [(folder, 0)]
    while stack:
        d, lvl = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if lvl < depth:
                                stack.append((e.path, lvl + 1))
                        elif e.name.lower().endswith(".exe") and not _HELPER_EXE.search(e.name):
                            sz = e.stat(follow_symlinks=False).st_size
                            if sz > best_size:
                                best, best_size = e.path, sz
                    except OSError:
                        continue
        except OSError:
            continue
    return best


def _steam_root():
    ok, v, _ = reg_real_read("HKCU", r"Software\Valve\Steam", "SteamPath")
    if ok and v:
        return os.path.normpath(str(v))
    for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Steam"), r"C:\Program Files (x86)\Steam"):
        if os.path.isdir(p):
            return p
    return None


def _steam_games():
    root = _steam_root()
    if not root:
        return []
    libs = [root]
    try:
        with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "r", encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                if p.lower() not in [x.lower() for x in libs]:
                    libs.append(p)
    except OSError:
        pass
    games = []
    skip = re.compile(r"steamworks|redistributable|proton|runtime|dedicated server|soundtrack|sdk", re.I)
    for lib in libs:
        sa = os.path.join(lib, "steamapps")
        try:
            names = [f for f in os.listdir(sa) if f.startswith("appmanifest_") and f.endswith(".acf")]
        except OSError:
            continue
        for fn in names:
            try:
                with open(os.path.join(sa, fn), "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            except OSError:
                continue
            appid = (re.search(r'"appid"\s+"(\d+)"', txt) or [None, ""])[1]
            name = (re.search(r'"name"\s+"([^"]+)"', txt) or [None, ""])[1]
            inst = (re.search(r'"installdir"\s+"([^"]+)"', txt) or [None, ""])[1]
            if not inst or skip.search(name):
                continue
            folder = os.path.join(sa, "common", inst)
            exe = None
            if appid in KNOWN_GAME_EXES and os.path.exists(os.path.join(folder, KNOWN_GAME_EXES[appid])):
                exe = os.path.join(folder, KNOWN_GAME_EXES[appid])
            elif os.path.isdir(folder):
                exe = _largest_exe(folder)
            if exe:
                games.append({"name": name, "exe": exe, "source": "Steam", "appid": appid, "folder": folder})
    return games


def _epic_games():
    d = os.path.expandvars(r"%PROGRAMDATA%\Epic\EpicGamesLauncher\Data\Manifests")
    out = []
    try:
        files = [f for f in os.listdir(d) if f.endswith(".item")]
    except OSError:
        return out
    for fn in files:
        try:
            with open(os.path.join(d, fn), "r", encoding="utf-8", errors="replace") as f:
                j = json.load(f)
        except (OSError, ValueError):
            continue
        loc, exe = j.get("InstallLocation") or "", j.get("LaunchExecutable") or ""
        cats = " ".join(j.get("AppCategories") or [])
        if not loc or not exe or ("games" not in cats and cats):
            continue
        p = os.path.normpath(os.path.join(loc, exe))
        if os.path.exists(p):
            out.append({"name": j.get("DisplayName") or os.path.basename(p), "exe": p, "source": "Epic", "appid": "", "folder": loc})
    return out


def _riot_games():
    out = []
    meta = os.path.expandvars(r"%PROGRAMDATA%\Riot Games\Metadata")
    for product, rel, nice in (("valorant.live", r"ShooterGame\Binaries\Win64\VALORANT-Win64-Shipping.exe", "VALORANT"),
                               ("league_of_legends.live", r"Game\League of Legends.exe", "League of Legends")):
        root = None
        try:
            with open(os.path.join(meta, product, product + ".product_settings.yaml"), "r", encoding="utf-8", errors="replace") as f:
                m = re.search(r'product_install_full_path:\s*"?([^"\r\n]+)', f.read())
                root = m.group(1).strip() if m else None
        except OSError:
            pass
        for cand in ([root] if root else []) + [r"C:\Riot Games\VALORANT\live" if nice == "VALORANT" else r"C:\Riot Games\League of Legends"]:
            p = os.path.normpath(os.path.join(cand, rel))
            if os.path.exists(p):
                out.append({"name": nice, "exe": p, "source": "Riot", "appid": "", "folder": cand})
                break
    return out


def find_games():
    """Installed games (Steam, Epic, Riot, plus exes you added) with their main executable."""
    if DEMO:
        return [dict(g) for g in DEMO_GAMES]
    if not IS_WIN:
        return []
    games = []
    for fn in (_steam_games, _epic_games, _riot_games):
        try:
            games.extend(fn())
        except Exception as e:
            log("game scan %s: %r" % (fn.__name__, e))
    for p in read_json(SETTINGS_FILE, {}).get("custom_games", []):
        if os.path.exists(p):
            games.append({"name": os.path.splitext(os.path.basename(p))[0], "exe": p, "source": "custom", "appid": "", "folder": os.path.dirname(p)})
    seen, out = set(), []
    for g in games:
        k = os.path.normcase(g["exe"])
        if k not in seen:
            seen.add(k)
            out.append(g)
    out.sort(key=lambda g: g["name"].lower())
    return out


def gpu_pref_get(exe):
    """0 = let Windows decide, 1 = power saving (integrated), 2 = high performance (discrete)."""
    ok, v, _ = reg_read("HKCU", GPU_PREF_KEY, exe)
    if not ok or not v:
        return 0
    m = re.search(r"GpuPreference=(\d)", str(v))
    return int(m.group(1)) if m else 0


def dx_pairs_set(old, key, value):
    """'A=1;B=2;' string with one pair replaced or added, the others kept."""
    pairs = [p for p in str(old or "").split(";") if p and not p.startswith(key + "=")]
    return "%s=%s;" % (key, value) + "".join(p + ";" for p in pairs)


# ---- network: ICMP ping without parsing localized ping.exe output ---------------------
def _icmp_windows(ip, count, interval, timeout_ms):
    import socket
    import struct
    iph = ctypes.WinDLL("iphlpapi")
    iph.IcmpCreateFile.restype = ctypes.c_void_p
    iph.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint16, ctypes.c_void_p,
                                 ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    iph.IcmpSendEcho.restype = ctypes.c_uint32
    iph.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
    h = iph.IcmpCreateFile()
    if not h or h == ctypes.c_void_p(-1).value:
        return []
    addr = struct.unpack("<I", socket.inet_aton(ip))[0]
    payload = ctypes.create_string_buffer(b"VOLT-PING-32-BYTES-PAYLOAD-DATA!", 32)
    reply = ctypes.create_string_buffer(256)
    rtts = []
    try:
        for i in range(count):
            t0 = time.perf_counter()
            n = iph.IcmpSendEcho(h, addr, payload, 32, None, reply, 256, int(timeout_ms))
            if n > 0:
                _, status, rtt = struct.unpack_from("<III", reply.raw, 0)
                rtts.append(float(rtt) if status == 0 else None)
            else:
                rtts.append(None)
            spent = time.perf_counter() - t0
            if i < count - 1 and interval > spent:
                time.sleep(interval - spent)
    finally:
        iph.IcmpCloseHandle(h)
    return rtts


def _tcp_ping(ip, count, interval, timeout_ms, port=53):
    import socket
    rtts = []
    for i in range(count):
        t0 = time.perf_counter()
        try:
            s = socket.create_connection((ip, port), timeout=timeout_ms / 1000.0)
            s.close()
            rtts.append(round((time.perf_counter() - t0) * 1000.0, 2))
        except OSError:
            rtts.append(None)
        if i < count - 1:
            time.sleep(interval)
    return rtts


def ping(ip, count=20, interval=0.1, timeout_ms=1000):
    if DEMO:
        import random
        rnd = random.Random(sum(map(ord, ip)))
        base = 3.0 if ip.startswith("192.168") else 18.0
        return [None if rnd.random() < 0.01 else round(base + abs(rnd.gauss(0, base * 0.35)), 1) for _ in range(count)]
    if not ip:
        return []
    try:
        if IS_WIN:
            return _icmp_windows(ip, count, interval, timeout_ms)
        return _tcp_ping(ip, count, interval, timeout_ms)
    except Exception as e:
        log("ping %s: %r" % (ip, e))
        return []


def ping_stats(rtts):
    got = [r for r in rtts if r is not None]
    if not rtts:
        return None
    loss = round(100.0 * (len(rtts) - len(got)) / len(rtts), 1)
    if not got:
        return {"avg": None, "min": None, "max": None, "jitter": None, "loss": loss, "n": len(rtts)}
    jit = [abs(a - b) for a, b in zip(got[1:], got[:-1])]
    return {"avg": round(sum(got) / len(got), 1), "min": round(min(got), 1), "max": round(max(got), 1),
            "p95": round(sorted(got)[max(0, int(len(got) * 0.95) - 1)], 1),
            "jitter": round(sum(jit) / len(jit), 1) if jit else 0.0, "loss": loss, "n": len(rtts)}


def wifi_info():
    """Signal %, band, radio type and link rate of the connected Wi-Fi, or None on Ethernet."""
    if DEMO:
        return {"signal": 74, "band": "5", "radio": "ax", "channel": 44, "rx_mbps": 866.0, "ssid": "home"}
    if not LIVE_WIN:
        return None
    rc, out, _ = run_cmd(["netsh", "wlan", "show", "interfaces"], 10)
    if rc != 0 or not out or not re.search(r"\bSSID\b", out):
        return None
    info = {}
    m = re.search(r"(\d{1,3})\s*%", out)
    info["signal"] = int(m.group(1)) if m else None
    m = re.search(r"802\.11\s?([a-z]{1,2})\b", out, re.I)
    info["radio"] = m.group(1).lower() if m else None
    m = re.search(r"\b(2[.,]4|5|6)\s*GHz", out, re.I)
    info["band"] = m.group(1).replace(",", ".") if m else None
    m = re.search(r"(?:Channel|Canal)\s*:\s*(\d+)", out, re.I)
    info["channel"] = int(m.group(1)) if m else None
    if info["band"] is None and info["channel"]:
        info["band"] = "2.4" if info["channel"] <= 14 else "5"
    m = re.search(r"\(Mbps\)\s*:\s*([\d.,]+)", out)
    info["rx_mbps"] = float(m.group(1).replace(",", ".")) if m else None
    m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
    info["ssid"] = m.group(1).strip() if m else ""
    return info


# ---- one PowerShell round trip for the slow CIM queries of the scan ---------------------
SCAN_PS = r"""
$r = [ordered]@{}
try { $r.vc = @(Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion, AdapterCompatibility, PNPDeviceID, @{n='DriverDate';e={ if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } }}) } catch {}
try { $r.dg = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard | Select-Object VirtualizationBasedSecurityStatus, SecurityServicesRunning, SecurityServicesConfigured } catch {}
try { $r.cs = Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, AutomaticManagedPagefile, PCSystemType } catch {}
try { $r.pf = @(Get-CimInstance Win32_PageFileUsage | Select-Object Name, AllocatedBaseSize, CurrentUsage, PeakUsage) } catch {}
try { $r.pd = @(Get-PhysicalDisk | Select-Object DeviceId, FriendlyName, @{n='MediaType';e={[string]$_.MediaType}}, @{n='BusType';e={[string]$_.BusType}}, @{n='Health';e={[string]$_.HealthStatus}}, Size) } catch {}
try { $r.rc = @(Get-PhysicalDisk | Get-StorageReliabilityCounter | Select-Object DeviceId, Temperature, TemperatureMax, Wear, ReadErrorsTotal, WriteErrorsTotal, PowerOnHours) } catch {}
try { $r.part = @(Get-Partition | Where-Object DriveLetter | Select-Object @{n='Letter';e={[string]$_.DriveLetter}}, DiskNumber) } catch {}
try { $r.na = @(Get-NetAdapter | Where-Object Status -eq 'Up' | Select-Object Name, InterfaceDescription, LinkSpeed, @{n='Medium';e={[string]$_.PhysicalMediaType}}) } catch {}
try { $r.gw = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric | Select-Object -First 1 NextHop, InterfaceAlias) } catch {}
try { $r.apps = @(Get-StartApps | Where-Object { $_.Name -match 'OMEN|Command Center|Victus|Vantage|Legion|Armoury|MSI Center|Dragon Center|Alienware|NitroSense|PredatorSense|Gaming Hub|NVIDIA|Afterburner|Extreme Tuning' } | Select-Object Name, AppID) } catch {}
$r | ConvertTo-Json -Depth 5 -Compress
"""


def scan_cim():
    if DEMO:
        return dict(DEMO_CIM)
    d = ps_json(SCAN_PS, 120)
    return d if isinstance(d, dict) else {}


# ---- storage ---------------------------------------------------------------------
def drives_info():
    if DEMO:
        return [dict(d) for d in DEMO_DRIVES]
    out = []
    if not psutil:
        return out
    try:
        parts = psutil.disk_partitions(all=False)
    except Exception:
        parts = []
    for p in parts:
        if IS_WIN and ("cdrom" in (p.opts or "") or not p.fstype):
            continue
        if not IS_WIN and not p.mountpoint.startswith("/"):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except Exception:
            continue
        out.append({"mount": p.mountpoint, "letter": p.mountpoint[:1].upper() if IS_WIN else p.mountpoint,
                    "fstype": p.fstype, "total": u.total, "used": u.used, "free": u.free, "pct": u.percent})
    return out


# ---- NVIDIA extended telemetry (clock-limit reasons) -----------------------------------
NV_REASON_BITS = {0x4: "power_cap", 0x8: "hw_slowdown", 0x20: "sw_thermal", 0x40: "hw_thermal", 0x80: "power_brake"}
_NV_REASON_FIELD = {"v": None}


def nv_reason_field():
    """clocks_event_reasons.active on current drivers, clocks_throttle_reasons.active on old ones."""
    if _NV_REASON_FIELD["v"] is not None:
        return _NV_REASON_FIELD["v"]
    _NV_REASON_FIELD["v"] = ""
    if NVSMI and not DEMO:
        for f in ("clocks_event_reasons.active", "clocks_throttle_reasons.active"):
            rc, out, _ = run_cmd([NVSMI, "--query-gpu=" + f, "--format=csv,noheader"], 8)
            if rc == 0 and out.strip() and "not a valid" not in out.lower():
                _NV_REASON_FIELD["v"] = f
                break
    return _NV_REASON_FIELD["v"]


class NvStream:
    """nvidia-smi in loop mode (-lms) instead of one process per sample: cheap, one line per interval. If the loop
    output stays silent (some drivers block-buffer it behind a pipe), it falls back to one query per interval."""
    BASE = ["temperature.gpu", "utilization.gpu", "clocks.gr", "clocks.mem", "power.draw", "power.limit", "pstate"]

    def __init__(self, interval_ms=1000):
        self.last = {}
        self.proc = None
        self.mode = "off"
        self._lines = 0
        self._stop_ev = threading.Event()
        self.fields = list(self.BASE)
        rf = nv_reason_field()
        if rf:
            self.fields.append(rf)
        if not NVSMI or DEMO:
            return
        try:
            self.proc = subprocess.Popen([NVSMI, "--query-gpu=" + ",".join(self.fields), "--format=csv,noheader,nounits",
                                          "-lms", str(int(interval_ms))], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         text=True, creationflags=CREATE_NO_WINDOW, bufsize=1)
            self.mode = "stream"
            threading.Thread(target=self._reader, daemon=True).start()
        except OSError as e:
            log("nvidia-smi stream: %s" % e)
            self.proc = None
        threading.Thread(target=self._watchdog, args=(interval_ms,), daemon=True).start()

    def _parse(self, line):
        parts = [p.strip() for p in line.strip().split(",")]
        if len(parts) < len(self.BASE):
            return False
        d = {"gpu_temp": _num(parts[0]), "gpu_util": _num(parts[1]), "gpu_clock": _num(parts[2]),
             "gpu_mem_clock": _num(parts[3]), "gpu_power": _num(parts[4]), "gpu_power_limit": _num(parts[5]),
             "gpu_pstate": parts[6]}
        if len(parts) > 7:
            try:
                d["gpu_reasons"] = int(parts[7], 16) if parts[7].lower().startswith("0x") else int(parts[7])
            except ValueError:
                pass
        self.last = d
        return True

    def _reader(self):
        try:
            for line in self.proc.stdout:
                if self._parse(line):
                    self._lines += 1
        except Exception as e:
            log("nvidia-smi stream reader: %r" % e)

    def _watchdog(self, interval_ms):
        if self._stop_ev.wait(3.0) or self._lines:
            return
        log("nvidia-smi loop output silent after 3 s, polling instead")
        self.mode = "poll"
        cmd = [NVSMI, "--query-gpu=" + ",".join(self.fields), "--format=csv,noheader,nounits"]
        while not self._stop_ev.is_set() and not self._lines:
            rc, out, _ = run_cmd(cmd, 5)
            if rc == 0 and (out or "").strip():
                self._parse(out.strip().splitlines()[0])
            self._stop_ev.wait(max(0.25, interval_ms / 1000.0))

    def read(self):
        return dict(self.last)

    def stop(self):
        self._stop_ev.set()
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:
                pass
            self.proc = None


def create_restore_point(desc="VOLT"):
    """System Restore point before bulk fixes. Windows allows one per 24 h by default; VOLT's own backup
    covers every change either way."""
    if DRY_RUN:
        return True, "simulated"
    if not ADMIN:
        return False, tr("ui.admin_req")
    script = ("$w = $null; Checkpoint-Computer -Description '%s' -RestorePointType MODIFY_SETTINGS -ErrorAction Stop "
              "-WarningAction SilentlyContinue -WarningVariable w; if ($w) { 'WARN: ' + ($w -join ' ') } else { 'OK' }"
              % desc.replace("'", ""))
    rc, out, err = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], 240)
    out = (out or "").strip()
    if out.endswith("OK") and not out.startswith("WARN"):
        return True, "ok"
    return False, (out.replace("WARN: ", "") or err or "").strip()[-240:]


# ---- demo data for the deep probes (--demo), consistent with demo_hardware() ----------------
_STEAM = r"C:\Program Files (x86)\Steam\steamapps\common"
DEMO_GAMES = [
    {"name": "Counter-Strike 2", "exe": _STEAM + r"\Counter-Strike Global Offensive\game\bin\win64\cs2.exe", "source": "Steam", "appid": "730",
     "folder": _STEAM + r"\Counter-Strike Global Offensive"},
    {"name": "Deadlock", "exe": _STEAM + r"\Deadlock\game\bin\win64\deadlock.exe", "source": "Steam", "appid": "1422450",
     "folder": _STEAM + r"\Deadlock"},
    {"name": "VALORANT", "exe": r"C:\Riot Games\VALORANT\live\ShooterGame\Binaries\Win64\VALORANT-Win64-Shipping.exe", "source": "Riot",
     "appid": "", "folder": r"C:\Riot Games\VALORANT\live"},
    {"name": "Cyberpunk 2077", "exe": r"D:\SteamLibrary\steamapps\common\Cyberpunk 2077\bin\x64\Cyberpunk2077.exe", "source": "Steam",
     "appid": "1091500", "folder": r"D:\SteamLibrary\steamapps\common\Cyberpunk 2077"},
]
DEMO_SERVICES = {
    "DiagTrack": {"display": "Connected User Experiences and Telemetry", "start": "automatic", "status": "running", "delayed": False},
    "dmwappushservice": {"display": "Device Management WAP Push message Routing Service", "start": "manual", "status": "stopped", "delayed": False},
    "SysMain": {"display": "SysMain", "start": "automatic", "status": "running", "delayed": False},
    "WSearch": {"display": "Windows Search", "start": "automatic", "status": "running", "delayed": True},
    "Spooler": {"display": "Print Spooler", "start": "automatic", "status": "running", "delayed": False},
    "Fax": {"display": "Fax", "start": "manual", "status": "stopped", "delayed": False},
    "MapsBroker": {"display": "Downloaded Maps Manager", "start": "automatic", "status": "stopped", "delayed": True},
    "wisvc": {"display": "Windows Insider Service", "start": "manual", "status": "stopped", "delayed": False},
    "TrkWks": {"display": "Distributed Link Tracking Client", "start": "automatic", "status": "running", "delayed": False},
    "RetailDemo": {"display": "Retail Demo Service", "start": "manual", "status": "stopped", "delayed": False},
}
DEMO_STARTUP = [
    {"id": "run:HKCU:64:Discord", "kind": "run", "name": "Discord", "command": r'"C:\Users\demo\AppData\Local\Discord\Update.exe" --processStart Discord.exe',
     "exe": r"C:\Users\demo\AppData\Local\Discord\Update.exe", "hive": "HKCU", "location": r"HKCU\...\Run", "enabled": True},
    {"id": "run:HKCU:64:Steam", "kind": "run", "name": "Steam", "command": r'"C:\Program Files (x86)\Steam\steam.exe" -silent',
     "exe": r"C:\Program Files (x86)\Steam\steam.exe", "hive": "HKCU", "location": r"HKCU\...\Run", "enabled": True},
    {"id": "run:HKCU:64:Spotify", "kind": "run", "name": "Spotify", "command": r'"C:\Users\demo\AppData\Roaming\Spotify\Spotify.exe" --autostart --minimized',
     "exe": r"C:\Users\demo\AppData\Roaming\Spotify\Spotify.exe", "hive": "HKCU", "location": r"HKCU\...\Run", "enabled": True},
    {"id": "run:HKCU:64:EpicGamesLauncher", "kind": "run", "name": "EpicGamesLauncher",
     "command": r'"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe" -silent',
     "exe": r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe", "hive": "HKCU",
     "location": r"HKCU\...\Run", "enabled": True},
    {"id": "run:HKCU:64:MicrosoftEdgeAutoLaunch", "kind": "run", "name": "MicrosoftEdgeAutoLaunch_0A1B2C",
     "command": r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --no-startup-window --win-session-start',
     "exe": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "hive": "HKCU", "location": r"HKCU\...\Run", "enabled": True},
    {"id": "run:HKCU:64:OneDrive", "kind": "run", "name": "OneDrive", "command": r'"C:\Program Files\Microsoft OneDrive\OneDrive.exe" /background',
     "exe": r"C:\Program Files\Microsoft OneDrive\OneDrive.exe", "hive": "HKCU", "location": r"HKCU\...\Run", "enabled": True},
    {"id": "run:HKCU:64:Riot Client", "kind": "run", "name": "Riot Client", "command": r'"C:\Riot Games\Riot Client\RiotClientServices.exe" --launch-background-mode',
     "exe": r"C:\Riot Games\Riot Client\RiotClientServices.exe", "hive": "HKCU", "location": r"HKCU\...\Run", "enabled": True},
    {"id": "run:HKLM:64:RtkAudUService", "kind": "run", "name": "RtkAudUService", "command": r'"C:\Windows\System32\RtkAudUService64.exe" -background',
     "exe": r"C:\Windows\System32\RtkAudUService64.exe", "hive": "HKLM", "location": r"HKLM\...\Run", "enabled": True},
    {"id": "run:HKLM:64:SecurityHealth", "kind": "run", "name": "SecurityHealth", "command": r"%windir%\system32\SecurityHealthSystray.exe",
     "exe": r"C:\Windows\system32\SecurityHealthSystray.exe", "hive": "HKLM", "location": r"HKLM\...\Run", "enabled": True},
    {"id": "run:HKLM:32:AdobeGCInvoker-1.0", "kind": "run", "name": "AdobeGCInvoker-1.0",
     "command": r'"C:\Program Files (x86)\Common Files\Adobe\AdobeGCClient\AGCInvokerUtility.exe"',
     "exe": r"C:\Program Files (x86)\Common Files\Adobe\AdobeGCClient\AGCInvokerUtility.exe", "hive": "HKLM", "location": r"HKLM\...\Run32", "enabled": True},
    {"id": "run:HKCU:64:Wallpaper Engine", "kind": "run", "name": "Wallpaper Engine",
     "command": r'"D:\SteamLibrary\steamapps\common\wallpaper_engine\wallpaper64.exe" -autostart',
     "exe": r"D:\SteamLibrary\steamapps\common\wallpaper_engine\wallpaper64.exe", "hive": "HKCU", "location": r"HKCU\...\Run", "enabled": False},
    {"id": "folder:HKCU:Logitech G HUB.lnk", "kind": "folder", "name": "Logitech G HUB", "command": r"...\Startup\Logitech G HUB.lnk",
     "exe": r"C:\Program Files\LGHUB\lghub.exe", "hive": "HKCU", "location": "Startup folder", "enabled": True},
    {"id": "uwp:MicrosoftWindows.Client.CBS:PhoneExperienceHost", "kind": "uwp", "name": "YourPhone (Phone Link)", "command": "Microsoft.YourPhone",
     "exe": "", "hive": "HKCU", "location": "Store app", "enabled": True},
    {"id": "uwp:MSTeams:TeamsTfwStartupTask", "kind": "uwp", "name": "Teams", "command": "MSTeams_8wekyb3d8bbwe", "exe": "", "hive": "HKCU",
     "location": "Store app", "enabled": True},
]
DEMO_PROGRAMS = [
    {"name": n, "publisher": pub, "version": ver, "size_mb": sz, "installed": inst, "uninstall": "demo", "quiet": "", "location": "",
     "key": "demo:%s" % n, "verdict": program_verdict(n)}
    for n, pub, ver, sz, inst in (
        ("7-Zip 24.08 (x64)", "Igor Pavlov", "24.08", 5.6, "2025-11-02"),
        ("Anaconda3 2024.06-1 (Python 3.12.4 64-bit)", "Anaconda, Inc.", "2024.06-1", 7812.0, "2025-06-14"),
        ("CCleaner", "Piriform Software", "6.30", 189.0, "2025-02-19"),
        ("Discord", "Discord Inc.", "1.0.9171", 402.1, "2026-08-30"),
        ("Driver Booster 12", "IObit", "12.0.0", 98.4, "2025-03-11"),
        ("FACEIT AC", "FACEIT Ltd", "2.1.12", 22.0, "2026-01-08"),
        ("Google Chrome", "Google LLC", "140.0.7339", 612.0, "2026-09-18"),
        ("McAfee LiveSafe", "McAfee, LLC", "16.0 R145", 1210.0, "2024-12-01"),
        ("Microsoft Edge", "Microsoft Corporation", "140.0.3485", 0.0, "2026-09-20"),
        ("NVIDIA Graphics Driver 581.15", "NVIDIA Corporation", "581.15", 0.0, "2026-05-12"),
        ("Opera GX Stable", "Opera Software", "121.0.5600", 402.0, "2026-07-02"),
        ("Python 3.12.4 (64-bit)", "Python Software Foundation", "3.12.4150.0", 102.0, "2025-06-14"),
        ("Razer Cortex", "Razer Inc.", "10.16.9", 310.0, "2025-04-22"),
        ("Riot Vanguard", "Riot Games, Inc.", "1.17.8", 30.0, "2026-02-10"),
        ("Spotify", "Spotify AB", "1.2.70", 356.0, "2026-09-01"),
        ("Steam", "Valve Corporation", "2.10.91.91", 0.0, "2025-01-05"),
        ("Visual Studio Code", "Microsoft Corporation", "1.104.2", 402.0, "2026-09-10"),
        ("WildTangent Games", "WildTangent", "1.1.1.83", 180.0, "2024-12-01"))
]
DEMO_APPX = [
    {"name": n, "nice": appx_nice(n), "full": n + "_1.0.0.0_x64__demo", "version": "1.0.0.0", "removable": True, "verdict": appx_verdict(n)}
    for n in ("Microsoft.BingNews", "Clipchamp.Clipchamp", "Microsoft.GetHelp", "SpotifyAB.SpotifyMusic", "Disney.37853FC22B2CE",
              "Microsoft.549981C3F5F10", "Microsoft.XboxGamingOverlay", "Microsoft.GamingApp", "NVIDIACorp.NVIDIAControlPanel",
              "Microsoft.WindowsCalculator", "Microsoft.Todos", "Microsoft.ZuneVideo")
]
DEMO_CIM = {
    "vc": [{"Name": "Intel(R) UHD Graphics 770", "DriverVersion": "31.0.101.5186", "AdapterCompatibility": "Intel Corporation",
            "PNPDeviceID": "PCI\\VEN_8086&DEV_A780", "DriverDate": "2025-12-01"},
           {"Name": "NVIDIA GeForce RTX 4070", "DriverVersion": "32.0.15.8115", "AdapterCompatibility": "NVIDIA",
            "PNPDeviceID": "PCI\\VEN_10DE&DEV_2786", "DriverDate": "2026-05-12"}],
    "dg": {"VirtualizationBasedSecurityStatus": 2, "SecurityServicesRunning": [2], "SecurityServicesConfigured": [2]},
    "cs": {"Manufacturer": "ASUS", "Model": "System Product Name", "AutomaticManagedPagefile": True, "PCSystemType": 1},
    "pf": [{"Name": "C:\\pagefile.sys", "AllocatedBaseSize": 4864, "CurrentUsage": 412, "PeakUsage": 980}],
    "pd": [{"DeviceId": "0", "FriendlyName": "Samsung SSD 990 PRO 1TB", "MediaType": "SSD", "BusType": "NVMe", "Health": "Healthy", "Size": 1000204886016},
           {"DeviceId": "1", "FriendlyName": "ST2000DM008-2UB102", "MediaType": "HDD", "BusType": "SATA", "Health": "Healthy", "Size": 2000398934016}],
    "rc": [{"DeviceId": "0", "Temperature": 41, "TemperatureMax": 81, "Wear": 3, "ReadErrorsTotal": 0, "WriteErrorsTotal": 0, "PowerOnHours": 6120},
           {"DeviceId": "1", "Temperature": 36, "TemperatureMax": 60, "Wear": None, "ReadErrorsTotal": 0, "WriteErrorsTotal": 0, "PowerOnHours": 14410}],
    "part": [{"Letter": "C", "DiskNumber": 0}, {"Letter": "D", "DiskNumber": 1}],
    "na": [{"Name": "Wi-Fi", "InterfaceDescription": "Intel(R) Wi-Fi 6E AX211 160MHz", "LinkSpeed": "866.7 Mbps", "Medium": "Native 802.11"}],
    "gw": [{"NextHop": "192.168.0.1", "InterfaceAlias": "Wi-Fi"}],
    "apps": [{"Name": "NVIDIA app", "AppID": "NVIDIA.App"}, {"Name": "MSI Afterburner", "AppID": "MSIAfterburner"}],
}
DEMO_DRIVES = [
    {"mount": "C:\\", "letter": "C", "fstype": "NTFS", "total": 999 * 1024 ** 3, "used": 902 * 1024 ** 3, "free": 97 * 1024 ** 3, "pct": 90.3},
    {"mount": "D:\\", "letter": "D", "fstype": "NTFS", "total": 1863 * 1024 ** 3, "used": 1204 * 1024 ** 3, "free": 659 * 1024 ** 3, "pct": 64.6},
]


# ---------------------------------------------------------------------------
# Tweak engine: every tweak backs up the original state on first apply and
# can restore it. State is read from the system, never assumed.
# ---------------------------------------------------------------------------

class Backup:
    def __init__(self):
        self.data = read_json(BACKUP_FILE, {})

    def has(self, tid):
        return tid in self.data

    def get(self, tid):
        return self.data.get(tid)

    def put(self, tid, payload):
        if tid not in self.data:          # first apply wins: that is the true original
            self.data[tid] = payload
            write_json(BACKUP_FILE, self.data)

    def drop(self, tid):
        if tid in self.data:
            del self.data[tid]
            write_json(BACKUP_FILE, self.data)


BACKUP = Backup()


class Tweak:
    """Base class. Subclasses implement _read_original, _apply, _revert, is_applied."""
    id = ""
    cat = "power"
    evidence = "situational"      # measured | situational | mixed | placebo | aim
    risk = "low"                  # none | low | med
    reboot = False
    relogin = False
    needs_admin = False

    def name(self):
        return tr("tweak.%s.n" % self.id)

    def what(self):
        return tr("tweak.%s.w" % self.id)

    def risk_text(self):
        return tr("tweak.%s.r" % self.id)

    def is_applied(self):
        raise NotImplementedError

    def _read_original(self):
        raise NotImplementedError

    def _apply(self):
        raise NotImplementedError

    def _revert(self, original):
        raise NotImplementedError

    def apply(self):
        if self.needs_admin and not ADMIN and not DRY_RUN:
            raise PermissionError(tr("ui.admin_req"))
        if not BACKUP.has(self.id):
            BACKUP.put(self.id, self._read_original())
        self._apply()
        log("applied %s" % self.id)

    def revert(self):
        orig = BACKUP.get(self.id)
        if orig is None:
            orig = self._default_original()
        self._revert(orig)
        BACKUP.drop(self.id)
        log("reverted %s" % self.id)

    def _default_original(self):
        return None


class RegTweak(Tweak):
    """values: list of (hive, path, name, target_value, reg_type)."""
    values = []

    def is_applied(self):
        for hive, path, name, val, rtype in self.values:
            ok, cur, _ = reg_read(hive, path, name)
            if not ok or str(cur) != str(val):
                return False
        return True

    def _read_original(self):
        out = []
        for hive, path, name, val, rtype in self.values:
            ok, cur, t = reg_read(hive, path, name)
            out.append({"hive": hive, "path": path, "name": name, "exists": ok, "value": cur, "type": t})
        return out

    def _apply(self):
        for hive, path, name, val, rtype in self.values:
            reg_write(hive, path, name, val, rtype)

    def _revert(self, original):
        for item in original or []:
            if item["exists"]:
                reg_write(item["hive"], item["path"], item["name"], item["value"], item["type"] or REG_DWORD)
            else:
                reg_delete(item["hive"], item["path"], item["name"])

    def _default_original(self):
        return [{"hive": h, "path": p, "name": n, "exists": False, "value": None, "type": t}
                for h, p, n, v, t in self.values]


GCS = r"System\GameConfigStore"
MMSP = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"


class GameDvrTweak(RegTweak):
    id, cat, evidence, risk = "game_dvr", "game", "measured", "none"
    needs_admin = True
    values = [("HKCU", GCS, "GameDVR_Enabled", 0, REG_DWORD),
              ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0, REG_DWORD),
              ("HKLM", r"SOFTWARE\Policies\Microsoft\Windows\GameDVR", "AllowGameDVR", 0, REG_DWORD)]


class GameModeTweak(RegTweak):
    id, cat, evidence, risk = "game_mode", "game", "mixed", "none"
    values = [("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1, REG_DWORD),
              ("HKCU", r"Software\Microsoft\GameBar", "AllowAutoGameMode", 1, REG_DWORD)]


class FseTweak(RegTweak):
    id, cat, evidence, risk = "fse", "game", "situational", "none"
    values = [("HKCU", GCS, "GameDVR_FSEBehaviorMode", 2, REG_DWORD),
              ("HKCU", GCS, "GameDVR_HonorUserFSEBehaviorMode", 1, REG_DWORD),
              ("HKCU", GCS, "GameDVR_DXGIHonorFSEWindowsCompatible", 1, REG_DWORD),
              ("HKCU", GCS, "GameDVR_EFSEFeatureFlags", 0, REG_DWORD)]


class HagsTweak(RegTweak):
    id, cat, evidence, risk = "hags", "game", "mixed", "low"
    reboot, needs_admin = True, True
    values = [("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2, REG_DWORD)]


class MouseAccelTweak(RegTweak):
    id, cat, evidence, risk = "mouse_accel", "input", "aim", "none"
    values = [("HKCU", r"Control Panel\Mouse", "MouseSpeed", "0", REG_SZ),
              ("HKCU", r"Control Panel\Mouse", "MouseThreshold1", "0", REG_SZ),
              ("HKCU", r"Control Panel\Mouse", "MouseThreshold2", "0", REG_SZ)]

    def _apply(self):
        RegTweak._apply(self)
        mouse_apply_flat()


class VisualFxTweak(RegTweak):
    id, cat, evidence, risk = "visual_fx", "visual", "placebo", "none"
    relogin = True
    values = [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects", "VisualFXSetting", 2, REG_DWORD)]


class TimerGlobalTweak(RegTweak):
    id, cat, evidence, risk = "timer_global", "timer", "measured", "none"
    reboot, needs_admin = True, True
    values = [("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel", "GlobalTimerResolutionRequests", 1, REG_DWORD)]


class MmSchedulerTweak(RegTweak):
    id, cat, evidence, risk = "mm_scheduler", "net", "situational", "low"
    needs_admin = True
    values = [("HKLM", MMSP, "NetworkThrottlingIndex", 0xFFFFFFFF, REG_DWORD),
              ("HKLM", MMSP, "SystemResponsiveness", 0, REG_DWORD)]


class NagleTweak(Tweak):
    id, cat, evidence, risk = "nagle", "net", "situational", "none"
    needs_admin = True
    IFACES = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"

    def _ifaces(self):
        return reg_subkeys("HKLM", self.IFACES)

    def is_applied(self):
        ifs = self._ifaces()
        if not ifs:
            return False
        for guid in ifs:
            p = self.IFACES + "\\" + guid
            ok1, v1, _ = reg_read("HKLM", p, "TcpAckFrequency")
            ok2, v2, _ = reg_read("HKLM", p, "TCPNoDelay")
            if not (ok1 and ok2 and v1 == 1 and v2 == 1):
                return False
        return True

    def _read_original(self):
        out = []
        for guid in self._ifaces():
            p = self.IFACES + "\\" + guid
            for name in ("TcpAckFrequency", "TCPNoDelay"):
                ok, v, t = reg_read("HKLM", p, name)
                out.append({"hive": "HKLM", "path": p, "name": name, "exists": ok, "value": v, "type": t})
        return out

    def _apply(self):
        for guid in self._ifaces():
            p = self.IFACES + "\\" + guid
            reg_write("HKLM", p, "TcpAckFrequency", 1, REG_DWORD)
            reg_write("HKLM", p, "TCPNoDelay", 1, REG_DWORD)

    def _revert(self, original):
        if not original:
            for guid in self._ifaces():
                p = self.IFACES + "\\" + guid
                reg_delete("HKLM", p, "TcpAckFrequency")
                reg_delete("HKLM", p, "TCPNoDelay")
            return
        for item in original:
            if item["exists"]:
                reg_write(item["hive"], item["path"], item["name"], item["value"], item["type"] or REG_DWORD)
            else:
                reg_delete(item["hive"], item["path"], item["name"])


class PowerPlanTweak(Tweak):
    id, cat, evidence, risk = "power_plan", "power", "measured", "low"

    def is_applied(self):
        guid, name = powercfg_active()
        n = (name or "").lower()
        return guid == GUID_HIGH or "ultimate" in n or "high" in n or "alto" in n or "máximo" in n or "maximo" in n

    def _read_original(self):
        guid, name = powercfg_active()
        return {"guid": guid or GUID_BALANCED, "name": name}

    def _apply(self):
        g = powercfg_ensure_ultimate() or GUID_HIGH
        if not powercfg_setactive(g):
            powercfg_setactive(GUID_HIGH)

    def _revert(self, original):
        powercfg_setactive((original or {}).get("guid") or GUID_BALANCED)


class PowerIndexTweak(Tweak):
    sub, setting, target = "", "", 0
    default_value = 0

    def is_applied(self):
        v = powercfg_get_index(self.sub, self.setting)
        return v is not None and int(v) == int(self.target)

    def _read_original(self):
        return {"index": powercfg_get_index(self.sub, self.setting)}

    def _apply(self):
        powercfg_set_index(self.sub, self.setting, self.target)

    def _revert(self, original):
        v = (original or {}).get("index")
        powercfg_set_index(self.sub, self.setting, self.default_value if v is None else v)


class CpuMinStateTweak(PowerIndexTweak):
    id, cat, evidence, risk = "cpu_min_state", "power", "situational", "low"
    sub, setting, target, default_value = SUB_PROCESSOR, PROCTHROTTLEMIN, 100, 5


class UsbSuspendTweak(PowerIndexTweak):
    id, cat, evidence, risk = "usb_suspend", "power", "situational", "none"
    sub, setting, target, default_value = SUB_USB, USB_SUSPEND, 0, 1


class PcieAspmTweak(PowerIndexTweak):
    id, cat, evidence, risk = "pcie_aspm", "power", "situational", "none"
    sub, setting, target, default_value = SUB_PCIE, PCIE_ASPM, 0, 1


class TimerResTweak(Tweak):
    id, cat, evidence, risk = "timer_res", "timer", "measured", "none"

    def is_applied(self):
        return TIMER.active

    def _read_original(self):
        return {"active": False}

    def _apply(self):
        if not TIMER.set(True):
            raise RuntimeError("NtSetTimerResolution failed")
        st = read_json(SETTINGS_FILE, {})
        st["timer_res_on"] = True
        write_json(SETTINGS_FILE, st)

    def _revert(self, original):
        TIMER.set(False)
        st = read_json(SETTINGS_FILE, {})
        st["timer_res_on"] = False
        write_json(SETTINGS_FILE, st)


class TcpTuningTweak(Tweak):
    id, cat, evidence, risk = "tcp_tuning", "net", "placebo", "low"
    needs_admin = True

    def is_applied(self):
        # Windows 11 ships with ECN disabled, so the OS state cannot tell "stock" from "tuned".
        return BACKUP.has(self.id)

    def _read_original(self):
        return netsh_get_global()

    def _apply(self):
        netsh_set_global(NETSH_TUNED)

    def _revert(self, original):
        vals = dict(NETSH_STOCK)
        for k in vals:
            if original and original.get(k):
                vals[k] = original[k]
        netsh_set_global(vals)


class PowerModeTweak(Tweak):
    """Windows 11 power mode slider (Settings > System > Power & battery > Power mode). On laptops this is
    what Intel Dynamic Tuning reads to set the CPU power limits."""
    id, cat, evidence, risk = "power_mode", "power", "measured", "none"
    mode_managed = False

    def is_applied(self):
        return power_overlay_get() == "performance"

    def _read_original(self):
        return {"overlay": power_overlay_get() or "balanced"}

    def _apply(self):
        if not power_overlay_set("performance"):
            raise RuntimeError("PowerSetActiveOverlayScheme failed (power mode only works on the Balanced plan)")

    def _revert(self, original):
        power_overlay_set((original or {}).get("overlay") or "balanced")


class WindowedOptTweak(Tweak):
    """Optimizations for windowed games: DX10/11 games in borderless/windowed get the flip presentation model."""
    id, cat, evidence, risk = "windowed_opt", "game", "situational", "none"
    mode_managed = False
    NAME = "DirectXUserGlobalSettings"

    def _cur(self):
        ok, v, _ = reg_read("HKCU", GPU_PREF_KEY, self.NAME)
        return v if ok else None

    def is_applied(self):
        return "SwapEffectUpgradeEnable=1" in str(self._cur() or "")

    def _read_original(self):
        v = self._cur()
        return {"exists": v is not None, "value": v}

    def _apply(self):
        reg_write("HKCU", GPU_PREF_KEY, self.NAME, dx_pairs_set(self._cur(), "SwapEffectUpgradeEnable", "1"), REG_SZ)

    def _revert(self, original):
        if original and original.get("exists"):
            reg_write("HKCU", GPU_PREF_KEY, self.NAME, original.get("value") or "", REG_SZ)
        else:
            reg_delete("HKCU", GPU_PREF_KEY, self.NAME)


class HibernateTweak(Tweak):
    """powercfg /hibernate off: deletes hiberfil.sys (often 40% of RAM) and disables Fast Startup."""
    id, cat, evidence, risk = "hibernate_off", "system", "measured", "low"
    needs_admin = True
    mode_managed = False

    def is_applied(self):
        return not hibernate_enabled()

    def _read_original(self):
        return {"enabled": hibernate_enabled()}

    def _set(self, on):
        if DRY_RUN:
            SIM.set("pc:hibernate", bool(on))
            return
        rc, out, err = run_cmd(["powercfg", "/hibernate", "on" if on else "off"], 30)
        if rc != 0:
            raise RuntimeError((err or out or "powercfg failed").strip()[-200:])

    def _apply(self):
        self._set(False)

    def _revert(self, original):
        if (original or {}).get("enabled", True):
            self._set(True)


class HvciTweak(RegTweak):
    """Core isolation > Memory integrity off. A security feature with a measurable cost in some games."""
    id, cat, evidence, risk = "hvci_off", "system", "situational", "med"
    reboot, needs_admin = True, True
    mode_managed = False
    values = [("HKLM", r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity",
               "Enabled", 0, REG_DWORD)]


TWEAKS = [PowerPlanTweak(), CpuMinStateTweak(), UsbSuspendTweak(), PcieAspmTweak(),
          GameDvrTweak(), GameModeTweak(), FseTweak(), HagsTweak(),
          MouseAccelTweak(),
          TimerResTweak(), TimerGlobalTweak(),
          MmSchedulerTweak(), NagleTweak(), TcpTuningTweak(),
          VisualFxTweak(),
          PowerModeTweak(), WindowedOptTweak(), HibernateTweak(), HvciTweak()]
TWEAK_BY_ID = {t.id: t for t in TWEAKS}
CATEGORIES = ["power", "game", "input", "timer", "net", "visual", "system"]


def tweak_states():
    out = {}
    for t in TWEAKS:
        try:
            out[t.id] = bool(t.is_applied())
        except Exception as e:
            log("state %s: %s" % (t.id, e))
            out[t.id] = False
    return out



# ---------------------------------------------------------------------------
# Dynamic fixes: reversible changes that are not fixed toggles (a service start
# type, one startup entry, the GPU preference of one game, a display refresh
# rate, TRIM). Same backup store as the tweaks (first apply wins); their ids
# carry a "kind:" prefix, so they never collide with tweak ids.
# ---------------------------------------------------------------------------
class Fix:
    kind = ""
    reboot = False

    def __init__(self, target, **kw):
        self.target = target
        self.kw = kw

    @property
    def id(self):
        return "%s:%s" % (self.kind, self.target)

    @property
    def needs_admin(self):
        return False

    def label(self):
        return str(self.target)

    def is_applied(self):
        raise NotImplementedError

    def _read_original(self):
        raise NotImplementedError

    def _apply(self):
        raise NotImplementedError

    def _revert(self, original):
        raise NotImplementedError

    def apply(self):
        if self.needs_admin and not ADMIN and not DRY_RUN:
            raise PermissionError(tr("ui.admin_req"))
        fresh = not BACKUP.has(self.id)
        if fresh:
            BACKUP.put(self.id, {"fix": self.kind, "target": self.target, "kw": self.kw, "orig": self._read_original()})
        try:
            self._apply()
        except Exception:
            if fresh:                  # nothing changed, so there is nothing to undo later
                BACKUP.drop(self.id)
            raise
        log("fix applied %s" % self.id)

    def revert(self):
        b = BACKUP.get(self.id)
        if b is None:
            return False
        if self.needs_admin and not ADMIN and not DRY_RUN:
            raise PermissionError(tr("ui.admin_req"))
        self._revert(b.get("orig"))
        BACKUP.drop(self.id)
        log("fix reverted %s" % self.id)
        return True


SERVICE_RANK = {"disabled": 0, "manual": 1, "automatic": 2, "delayed": 2}


class ServiceFix(Fix):
    """kw: start = manual | disabled, stop = True to stop it now."""
    kind = "svc"

    @property
    def needs_admin(self):
        return True

    def label(self):
        return (service_info(self.target) or {}).get("display") or self.target

    def is_applied(self):
        i = service_info(self.target)
        if not i:
            return False
        want = self.kw.get("start", "disabled")
        return SERVICE_RANK.get(i.get("start"), 2) <= SERVICE_RANK.get(want, 0)

    def _read_original(self):
        i = service_info(self.target) or {}
        start = i.get("start") or "manual"
        if start == "automatic" and i.get("delayed"):
            start = "delayed"
        return {"start": start, "running": i.get("status") == "running"}

    def _apply(self):
        ok, msg = service_set(self.target, self.kw.get("start", "disabled"), False if self.kw.get("stop", True) else None)
        if not ok:
            raise RuntimeError(msg or "sc.exe failed")

    def _revert(self, original):
        o = original or {}
        ok, msg = service_set(self.target, o.get("start") or "manual", True if o.get("running") else None)
        if not ok:
            raise RuntimeError(msg or "sc.exe failed")


class StartupFix(Fix):
    """kw: entry = the dict from startup_entries(). Disabling keeps the program installed; it just stops
    launching at logon (identical to Task Manager > Startup apps > Disable)."""
    kind = "su"

    @property
    def needs_admin(self):
        e = self.kw.get("entry") or {}
        return e.get("ahive", e.get("hive")) == "HKLM" and e.get("kind") != "uwp"

    def label(self):
        return (self.kw.get("entry") or {}).get("name") or self.target

    def _fresh(self):
        now = time.time()
        if _SU_CACHE["v"] is None or now - _SU_CACHE["t"] > 2.0:
            _SU_CACHE["v"], _SU_CACHE["t"] = startup_entries(), now
        for e in _SU_CACHE["v"]:
            if e["id"] == self.target:
                return e
        return None

    def is_applied(self):
        e = self._fresh()
        return e is not None and not e.get("enabled")

    def _read_original(self):
        return {"raw": startup_raw_state(self.kw["entry"])}

    def _apply(self):
        startup_set_enabled(self.kw["entry"], False)

    def _revert(self, original):
        startup_restore_raw(self.kw["entry"], (original or {}).get("raw"))


class GpuPrefFix(Fix):
    """kw: pref (2 = high performance / discrete GPU), name. Windows Settings > System > Display > Graphics."""
    kind = "gpu"

    def label(self):
        return self.kw.get("name") or os.path.basename(self.target)

    def is_applied(self):
        return gpu_pref_get(self.target) == int(self.kw.get("pref", 2))

    def _read_original(self):
        ok, v, _ = reg_read("HKCU", GPU_PREF_KEY, self.target)
        return {"exists": bool(ok), "value": v}

    def _apply(self):
        ok, v, _ = reg_read("HKCU", GPU_PREF_KEY, self.target)
        reg_write("HKCU", GPU_PREF_KEY, self.target, dx_pairs_set(v if ok else "", "GpuPreference", int(self.kw.get("pref", 2))), REG_SZ)

    def _revert(self, original):
        if original and original.get("exists"):
            reg_write("HKCU", GPU_PREF_KEY, self.target, original.get("value") or "", REG_SZ)
        else:
            reg_delete("HKCU", GPU_PREF_KEY, self.target)


class RefreshFix(Fix):
    """kw: hz. Runs one display at its highest refresh rate at the current resolution."""
    kind = "hz"

    def label(self):
        return "%s  %s Hz" % (self.target, self.kw.get("hz"))

    def _cur(self):
        for d in display_info():
            if d["device"] == self.target:
                return d
        return None

    def is_applied(self):
        d = self._cur()
        return bool(d) and d["hz"] >= int(self.kw.get("hz") or 0)

    def _read_original(self):
        d = self._cur()
        return {"hz": d["hz"] if d else None}

    def _apply(self):
        ok, msg = display_set_hz(self.target, int(self.kw["hz"]))
        if not ok:
            raise RuntimeError(msg)

    def _revert(self, original):
        if original and original.get("hz"):
            display_set_hz(self.target, int(original["hz"]))


class TrimFix(Fix):
    kind = "trim"

    @property
    def needs_admin(self):
        return True

    def is_applied(self):
        return trim_enabled() is True

    def _read_original(self):
        return {"enabled": trim_enabled()}

    def _apply(self):
        if not trim_set(True):
            raise RuntimeError("fsutil behavior set DisableDeleteNotify 0 failed")

    def _revert(self, original):
        if original and original.get("enabled") is False:
            trim_set(False)


FIX_KINDS = {c.kind: c for c in (ServiceFix, StartupFix, GpuPrefFix, RefreshFix, TrimFix)}


def make_fix(spec):
    """spec: {'kind', 'target', 'kw'} as stored in a recommendation."""
    cls = FIX_KINDS.get(spec.get("kind"))
    return cls(spec.get("target"), **(spec.get("kw") or {})) if cls else None


def fix_from_backup(fid):
    b = BACKUP.get(fid)
    if not isinstance(b, dict) or b.get("fix") not in FIX_KINDS:
        return None
    return FIX_KINDS[b["fix"]](b.get("target"), **(b.get("kw") or {}))


def active_fixes():
    return [f for f in (fix_from_backup(k) for k in list(BACKUP.data) if ":" in k) if f is not None]


def revert_all_fixes(progress=None):
    done, errors = 0, []
    for f in active_fixes():
        try:
            if progress:
                progress(f.label())
            if f.revert():
                done += 1
        except Exception as e:
            errors.append("%s: %s" % (f.label(), e))
    return done, errors


def restore_everything(progress=None):
    """Every tweak and every dynamic fix VOLT ever applied goes back to the original value."""
    on, off, errors = apply_mode(BUILTIN_MODES[0], progress)
    n, errs = revert_all_fixes(progress)
    return on, off + n, errors + errs


# ---------------------------------------------------------------------------
# Modes and presets
# ---------------------------------------------------------------------------
SAFE_SET = ["power_plan", "game_dvr", "mouse_accel", "usb_suspend", "pcie_aspm", "timer_res"]
COMP_SET = SAFE_SET + ["cpu_min_state", "fse", "mm_scheduler", "nagle", "timer_global"]
MAX_SET = COMP_SET + ["hags", "game_mode", "visual_fx", "tcp_tuning"]

BUILTIN_MODES = [
    {"id": "stock", "tweaks": [], "gpu_pl": "default", "gpu_lock": False, "ab_profile": None, "builtin": True},
    {"id": "safe", "tweaks": SAFE_SET, "gpu_pl": None, "gpu_lock": False, "ab_profile": None, "builtin": True},
    {"id": "comp", "tweaks": COMP_SET, "gpu_pl": "max", "gpu_lock": True, "ab_profile": None, "builtin": True},
    {"id": "max", "tweaks": MAX_SET, "gpu_pl": "max", "gpu_lock": True, "ab_profile": None, "builtin": True},
]


def mode_title(m):
    if m.get("builtin"):
        return tr("pre.%s" % m["id"])
    return m.get("name", "?")


def mode_desc(m):
    if m.get("builtin"):
        return tr("pre.%s_d" % m["id"])
    parts = [tr("pre.tweaks", len(m.get("tweaks", [])))]
    if m.get("gpu_pl"):
        parts.append(tr("pre.gpu_pl", m["gpu_pl"]))
    if m.get("gpu_lock"):
        parts.append(tr("pre.gpu_lock"))
    if m.get("ab_profile"):
        parts.append(tr("pre.ab", m["ab_profile"]))
    return ", ".join(parts)


def load_presets():
    return read_json(PRESETS_FILE, [])


def save_presets(items):
    write_json(PRESETS_FILE, items)


def apply_mode(mode, progress=None):
    """Applies a mode. Returns (turned_on, reverted, errors)."""
    wanted = set(mode.get("tweaks", []))
    on, off, errors = 0, 0, []
    for t in TWEAKS:
        try:
            applied = t.is_applied()
            if t.id in wanted and not applied:
                if progress:
                    progress(t.name())
                t.apply()
                on += 1
            elif t.id not in wanted and (BACKUP.has(t.id) or (t.id == "timer_res" and applied)):
                if not getattr(t, "mode_managed", True) and mode.get("id") != "stock":
                    continue
                if progress:
                    progress(t.name())
                t.revert()
                off += 1
        except Exception as e:
            errors.append("%s: %s" % (t.name(), e))
    g = query_gpu()
    if g.ok:
        pl = mode.get("gpu_pl")
        try:
            if pl == "max" and g.power_max:
                gpu_set_power_limit(g.power_max)
            elif pl == "default" and g.power_default:
                gpu_set_power_limit(g.power_default)
            elif isinstance(pl, (int, float)):
                gpu_set_power_limit(pl)
            if mode.get("gpu_lock") is not None:
                gpu_lock_clocks(bool(mode.get("gpu_lock")), g.max_clock)
        except Exception as e:
            errors.append("GPU: %s" % e)
        if mode.get("ab_profile"):
            ok, msg = afterburner_apply_profile(int(mode["ab_profile"]))
            if not ok:
                errors.append(msg)
    return on, off, errors


def current_state_as_preset(name):
    states = tweak_states()
    g = query_gpu()
    return {"id": "custom_%d" % int(time.time()), "name": name, "builtin": False,
            "tweaks": [k for k, v in states.items() if v],
            "gpu_pl": g.power_limit if g.ok else None,
            "gpu_lock": g.locked if g.ok else False,
            "ab_profile": SIM.get("gpu:ab_profile") if DRY_RUN else read_json(SETTINGS_FILE, {}).get("ab_profile")}


def tune_level(states):
    ids = COMP_SET
    done = sum(1 for i in ids if states.get(i))
    return int(round(100.0 * done / len(ids)))


# ---------------------------------------------------------------------------
# Benchmark engine
# ---------------------------------------------------------------------------

def _cpu_work(seconds):
    """Mixed integer/float loop. Returns iterations done. Top-level so it can be pickled."""
    end = time.perf_counter() + seconds
    n = 0
    x = 0.0
    while time.perf_counter() < end:
        for i in range(2000):
            x = x * 0.999 + math.sqrt(i + 1.0)
        n += 2000
    return n


def bench_cpu_single(seconds=3.0):
    n = _cpu_work(seconds)
    return round(n / seconds / 1000.0, 1)          # kilo-iterations per second


def bench_cpu_multi(seconds=3.0, workers=None):
    workers = workers or (os.cpu_count() or 2)
    try:
        ctx = multiprocessing.get_context("spawn")
        pool = ctx.Pool(workers)
        try:
            results = pool.map_async(_cpu_work, [seconds] * workers).get(timeout=seconds * 3 + 30)
        finally:
            pool.terminate()
        return round(sum(results) / seconds / 1000.0, 1)
    except Exception as e:
        log("multi bench fell back to threads: %s" % e)
        results = []
        def worker():
            results.append(_cpu_work(seconds))
        ths = [threading.Thread(target=worker) for _ in range(workers)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        return round(sum(results) / seconds / 1000.0, 1)


def bench_memory(size_mb=256, rounds=6):
    src = bytearray(os.urandom(1024 * 1024)) * size_mb
    t0 = time.perf_counter()
    for _ in range(rounds):
        dst = bytes(src)
    dt = time.perf_counter() - t0
    del dst
    return round((size_mb * rounds / 1024.0) / dt, 2)   # GB/s copied


def bench_disk(size_mb=256):
    path = os.path.join(DATA_DIR, "_disk_bench.tmp")
    block = os.urandom(4 * 1024 * 1024)
    try:
        t0 = time.perf_counter()
        with open(path, "wb") as f:
            for _ in range(size_mb // 4):
                f.write(block)
            f.flush()
            os.fsync(f.fileno())
        tw = time.perf_counter() - t0
        t0 = time.perf_counter()
        with open(path, "rb") as f:
            while f.read(8 * 1024 * 1024):
                pass
        tr_ = time.perf_counter() - t0
        return round(size_mb / tw, 0), round(size_mb / tr_, 0)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def timer_resolution_ms():
    """Current system timer resolution via NtQueryTimerResolution (Windows only)."""
    if not IS_WIN:
        return None
    try:
        ntdll = ctypes.WinDLL("ntdll")
        mn, mx, cur = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
        ntdll.NtQueryTimerResolution(ctypes.byref(mn), ctypes.byref(mx), ctypes.byref(cur))
        return round(cur.value / 10000.0, 3)
    except Exception as e:
        log("NtQueryTimerResolution: %s" % e)
        return None


def bench_timer_jitter(samples=300):
    """1 ms sleeps through the legacy kernel timer (kernel32.Sleep), which honours the global
    timer resolution. Python's time.sleep on 3.11+ uses a high-resolution waitable timer and
    would hide the effect of the resolution tweak."""
    sleep_fn = None
    if IS_WIN:
        try:
            k32 = ctypes.WinDLL("kernel32")
            sleep_fn = lambda: k32.Sleep(1)
        except Exception:
            sleep_fn = None
    if sleep_fn is None:
        sleep_fn = lambda: time.sleep(0.001)
    times = []
    for _ in range(samples):
        t0 = time.perf_counter()
        sleep_fn()
        times.append((time.perf_counter() - t0) * 1000.0)
    times.sort()
    return round(statistics.mean(times), 3), round(times[int(len(times) * 0.99) - 1], 3)


def synthetic_total(s):
    return int(round(s["cpu_single"] * 0.5 + s["cpu_multi"] * 0.05 + s["mem_gbs"] * 150
                     + min(s["disk_read"], 4000) / 20.0 - min(s["timer_p99"], 20) * 20))


def run_synthetic(report):
    """report(stage_key) is called before each stage. Returns the synth dict."""
    s = {}
    report("bench.cpu1")
    s["cpu_single"] = bench_cpu_single()
    report("bench.cpun")
    s["cpu_multi"] = bench_cpu_multi()
    report("bench.mem")
    s["mem_gbs"] = bench_memory()
    report("bench.disk")
    s["disk_write"], s["disk_read"] = bench_disk()
    report("bench.jitter")
    s["timer_mean"], s["timer_p99"] = bench_timer_jitter()
    s["timer_res_ms"] = timer_resolution_ms()
    s["total"] = synthetic_total(s)
    return s


# ---- frametime statistics --------------------------------------------------
def percentile(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = int(math.floor(k))
    c = min(f + 1, len(sorted_vals) - 1)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def frametime_stats(ft):
    """ft: list of frametimes in ms. 1% / 0.1% lows use the percentile method (1000 / p99 frametime)."""
    ft = [x for x in ft if x and x > 0]
    if len(ft) < 10:
        return None
    srt = sorted(ft)
    total_ms = sum(ft)
    avg = 1000.0 * len(ft) / total_ms
    p99 = percentile(srt, 99)
    p999 = percentile(srt, 99.9)
    med = percentile(srt, 50)
    stutters = sum(1 for x in ft if x > 2.5 * med)
    minutes = total_ms / 60000.0
    return {"frames": len(ft), "seconds": round(total_ms / 1000.0, 1), "avg_fps": round(avg, 1),
            "low1": round(1000.0 / p99, 1), "low01": round(1000.0 / p999, 1),
            "ft_avg": round(1000.0 / avg, 2), "ft_p99": round(p99, 2), "ft_p999": round(p999, 2),
            "ft_max": round(srt[-1], 2), "ft_min": round(srt[0], 2),
            "ft_stdev": round(statistics.pstdev(ft), 2),
            "stutters": stutters, "stutters_per_min": round(stutters / minutes, 1) if minutes > 0 else 0.0,
            "consistency": round(100.0 * (1000.0 / p99) / avg, 0)}


def stats_from_manual(avg, low1):
    return {"frames": 0, "seconds": 0, "avg_fps": float(avg), "low1": float(low1), "low01": None,
            "ft_avg": round(1000.0 / avg, 2) if avg else None, "ft_p99": round(1000.0 / low1, 2) if low1 else None,
            "ft_p999": None, "ft_max": None, "ft_min": None, "ft_stdev": None, "stutters": None,
            "stutters_per_min": None, "consistency": round(100.0 * low1 / avg, 0) if avg else None}


def summarize_sensors(samples):
    def avg(key):
        vals = [s[key] for s in samples if s.get(key) is not None]
        return round(sum(vals) / len(vals), 1) if vals else None
    def mx(key):
        vals = [s[key] for s in samples if s.get(key) is not None]
        return round(max(vals), 1) if vals else None
    if not samples:
        return {}
    return {"cpu_avg": avg("cpu"), "cpu_max": mx("cpu"), "gpu_util_avg": avg("gpu_util"),
            "gpu_temp_max": mx("gpu_temp"), "gpu_clock_avg": avg("gpu_clock"), "gpu_power_avg": avg("gpu_power"),
            "gpu_power_limit": mx("gpu_power_limit"), "vram_max": mx("vram_used"), "cpu_temp_max": mx("cpu_temp"),
            "samples": len(samples)}


# ---- PresentMon ------------------------------------------------------------
FT_COLUMNS = ["frametime", "msbetweenpresents", "ms_between_presents", "frame_time"]


def parse_frametime_csv(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        lines = [ln for ln in f if not ln.startswith("#")]
    if not lines:
        return []
    reader = csv.DictReader(io.StringIO("".join(lines)))
    col = None
    for name in reader.fieldnames or []:
        if name.strip().lower() in FT_COLUMNS:
            col = name
            break
    if col is None:
        return []
    out = []
    for row in reader:
        try:
            v = float(row[col])
            if v > 0:
                out.append(v)
        except (ValueError, TypeError, KeyError):
            continue
    return out


def presentmon_capture(exe, process, seconds, sensor_cb=None, stop_flag=None):
    """Runs PresentMon for `seconds`, sampling sensors every second. Returns (frametimes, samples, message)."""
    out_csv = os.path.join(DATA_DIR, "_capture.csv")
    try:
        os.remove(out_csv)
    except OSError:
        pass
    samples = []
    if DEMO:
        for i in range(int(seconds)):
            if stop_flag and stop_flag():
                break
            s = sample_sensors()
            samples.append(s)
            if sensor_cb:
                sensor_cb(s, i)
            time.sleep(0.05)
        return demo_frametimes(seconds), demo_sensor_track(int(seconds)), tr("bench.demo_capture")
    variants = [["--process_name", process, "--output_file", out_csv, "--timed", str(int(seconds)),
                 "--terminate_after_timed", "--stop_existing_session", "--no_console_stats"],
                ["-process_name", process, "-output_file", out_csv, "-timed", str(int(seconds)),
                 "-terminate_after_timed", "-stop_existing_session", "-no_top"]]
    proc = None
    last_err = ""
    for args in variants:
        try:
            proc = subprocess.Popen([exe] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, creationflags=CREATE_NO_WINDOW)
        except OSError as e:
            return [], [], str(e)
        t0 = time.time()
        i = 0
        while proc.poll() is None:
            if stop_flag and stop_flag():
                proc.terminate()
                break
            s = sample_sensors()
            samples.append(s)
            if sensor_cb:
                sensor_cb(s, i)
            i += 1
            time.sleep(max(0.0, 1.0 - ((time.time() - t0) - i)))
            if time.time() - t0 > seconds + 15:
                proc.terminate()
                break
        out = proc.stdout.read() if proc.stdout else ""
        if os.path.exists(out_csv) and os.path.getsize(out_csv) > 100:
            break
        last_err = out.strip()[-400:]
        if (time.time() - t0) > 3:          # ran for a while but produced nothing: do not retry with other flags
            break
    if not os.path.exists(out_csv):
        return [], samples, last_err or tr("bench.no_frames")
    ft = parse_frametime_csv(out_csv)
    return ft, samples, "" if ft else (last_err or tr("bench.no_frames"))


# ---- run storage -----------------------------------------------------------
class RunStore:
    def __init__(self):
        self.runs = read_json(RUNS_FILE, [])

    def save(self):
        write_json(RUNS_FILE, self.runs)

    def add(self, run):
        run["id"] = "%s_%d" % (run["type"], int(time.time() * 1000))
        run["when"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.runs.append(run)
        self.save()
        return run

    def delete(self, rid):
        self.runs = [r for r in self.runs if r["id"] != rid]
        self.save()

    def clear(self):
        self.runs = []
        self.save()

    def get(self, rid):
        for r in self.runs:
            if r["id"] == rid:
                return r
        return None

    def latest_game(self):
        for r in reversed(self.runs):
            if r["type"] in ("game", "import", "manual"):
                return r
        return None


RUNS = RunStore()


def make_run(rtype, label, hw, states, frametimes=None, samples=None, synth=None, manual=None):
    run = {"type": rtype, "label": label or "", "mode": mode_label(states),
           "hw": {k: hw.get(k) for k in ("cpu", "gpu", "ram_speed", "ram_rated", "refresh_hz", "gen", "gpu_max_clock")},
           "tweaks": [k for k, v in states.items() if v]}
    if frametimes:
        run["frametimes"] = [round(x, 3) for x in frametimes[:200000]]
        run["stats"] = frametime_stats(frametimes)
    if manual:
        run["stats"] = stats_from_manual(*manual)
    if samples:
        run["sensors"] = samples
        run["sensors_summary"] = summarize_sensors(samples)
    if synth:
        run["synth"] = synth
    return run


def mode_label(states):
    on = {k for k, v in states.items() if v}
    for m in reversed(BUILTIN_MODES):
        if set(m["tweaks"]) and set(m["tweaks"]).issubset(on):
            return m["id"]
    return "custom" if on else "stock"


# ---------------------------------------------------------------------------
# Stress test engine. CPU: float64 matrix multiply through numpy's BLAS (the
# LINPACK kind of load IntelBurnTest and OCCT use) with every result checked
# against a reference. RAM: pattern write + verify. GPU: a raymarched fractal
# shader in a child process, with a pixel-exact re-render check. Telemetry:
# PDH counters (effective clock, firmware limit, thermal zones) + nvidia-smi.
# ---------------------------------------------------------------------------
STRESS_KINDS = ["cpu", "ram", "gpu", "combo", "full"]


def numpy_available():
    try:
        import importlib.util
        return importlib.util.find_spec("numpy") is not None
    except Exception:
        return False


def _np():
    try:
        import numpy
        return numpy
    except Exception:
        return None


def _scalar_block():
    x, acc = 0.0, 0
    for i in range(1, 3001):
        x = x * 0.9990001 + math.sqrt(i) * math.sin(i * 0.001)
        acc = (acc * 1103515245 + i) & 0xFFFFFFFF
    return x, acc


def _stress_cpu_worker(wid, stop_evt, q, seconds, use_numpy):
    """Top-level (picklable) worker. Messages: (wid, flops, errors, exact) every ~0.5 s, (wid, None, 0, exact) at the end,
    (wid, 0, 0, exact, 'error text') if it crashed."""
    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ[k] = "1"
    end = time.perf_counter() + seconds
    last = time.perf_counter()
    flops, errors, exact = 0.0, 0, True
    try:
        np = _np() if use_numpy else None
        if np is not None:
            n = 384
            rng = np.random.RandomState(1234 + wid)
            a, b = rng.standard_normal((n, n)), rng.standard_normal((n, n))
            ref, c = np.empty((n, n)), np.empty((n, n))
            np.matmul(a, b, out=ref)
            np.matmul(a, b, out=c)
            exact = bool(np.array_equal(c, ref))       # BLAS is bit-reproducible here: compare exactly
            per = 2.0 * n ** 3
            while not stop_evt.is_set():
                now = time.perf_counter()
                if now >= end:
                    break
                np.matmul(a, b, out=c)
                if not (np.array_equal(c, ref) if exact else np.allclose(c, ref, rtol=1e-9, atol=1e-9)):
                    errors += 1
                flops += per
                if now - last >= 0.5:
                    q.put((wid, flops, errors, exact))
                    flops, errors, last = 0.0, 0, now
        else:
            ref = _scalar_block()
            per = 3000 * 14.0
            while not stop_evt.is_set():
                now = time.perf_counter()
                if now >= end:
                    break
                if _scalar_block() != ref:
                    errors += 1
                flops += per
                if now - last >= 0.5:
                    q.put((wid, flops, errors, exact))
                    flops, errors, last = 0.0, 0, now
    except Exception as e:
        q.put((wid, 0.0, 0, exact, repr(e)[:200]))
    q.put((wid, flops, errors, exact))
    q.put((wid, None, 0, exact))


def _stress_ram_worker(wid, stop_evt, q, mb, seconds):
    """Fills its share of RAM with address-derived and constant patterns, reads everything back and counts every
    mismatching 64-bit word. Messages: (wid, bytes, errors, mb_allocated)."""
    end = time.perf_counter() + seconds
    last = time.perf_counter()
    done_bytes, errors, allocated = 0, 0, 0
    try:
        np = _np()
        if np is not None:
            elems = 8 * 1024 * 1024
            blocks = []
            for _ in range(max(1, int(mb // 64))):
                try:
                    blocks.append(np.empty(elems, dtype=np.uint64))
                except MemoryError:
                    break
            allocated = len(blocks) * 64
            idx = np.arange(elems, dtype=np.uint64)
            mul = np.uint64(0x9E3779B97F4A7C15)
            k = 0
            while not stop_evt.is_set() and time.perf_counter() < end:
                k += 1
                const = (k % 3 == 0)
                cval = np.uint64(0xAAAAAAAAAAAAAAAA if k % 2 else 0x5555555555555555)
                pats = [np.uint64(((k * 0x2545F4914F6CDD1D) ^ (wid << 48) ^ bi) & 0xFFFFFFFFFFFFFFFF) for bi in range(len(blocks))]
                for bi, blk in enumerate(blocks):
                    if stop_evt.is_set():
                        break
                    if const:
                        blk.fill(cval)
                    else:
                        np.multiply(idx, mul, out=blk)
                        np.bitwise_xor(blk, pats[bi], out=blk)
                for bi, blk in enumerate(blocks):
                    if stop_evt.is_set():
                        break
                    if const:
                        bad = int(np.count_nonzero(blk != cval))
                    else:
                        exp = np.multiply(idx, mul)
                        np.bitwise_xor(exp, pats[bi], out=exp)
                        bad = int(np.count_nonzero(blk != exp))
                        del exp
                    errors += bad
                    done_bytes += 2 * elems * 8
                    now = time.perf_counter()
                    if now - last >= 0.5:
                        q.put((wid, done_bytes, errors, allocated))
                        done_bytes, errors, last = 0, 0, now
        else:
            size = 64 * 1024 * 1024
            bufs = []
            for _ in range(max(1, int(mb // 64))):
                try:
                    bufs.append(bytearray(size))
                except MemoryError:
                    break
            allocated = len(bufs) * 64
            k = 0
            while not stop_evt.is_set() and time.perf_counter() < end:
                k += 1
                pat = bytes(((k * 37 + i * 11 + wid) & 0xFF) for i in range(64)) * (size // 64)
                for b in bufs:
                    b[:] = pat
                for b in bufs:
                    if b != pat:
                        errors += 1
                    done_bytes += 2 * size
                    now = time.perf_counter()
                    if now - last >= 0.5:
                        q.put((wid, done_bytes, errors, allocated))
                        done_bytes, errors, last = 0, 0, now
    except Exception as e:
        q.put((wid, 0, 0, allocated, repr(e)[:200]))
    q.put((wid, done_bytes, errors, allocated))
    q.put((wid, None, 0, allocated))


GPU_VS = "#version 120\nvarying vec2 uv;\nvoid main(){ uv = gl_Vertex.xy*0.5+0.5; gl_Position = vec4(gl_Vertex.xy,0.0,1.0); }"
GPU_FS = """#version 120
varying vec2 uv;
uniform float t;
uniform vec2 res;
float de(vec3 p, out float trap){
  vec3 z = p; float dr = 1.0; float r = 0.0; trap = 1e9;
  for(int i=0;i<10;i++){
    r = length(z);
    if(r>2.0) break;
    float th = acos(clamp(z.z/r,-1.0,1.0)) * 8.0 + t*0.3;
    float ph = atan(z.y, z.x) * 8.0;
    dr = pow(r, 7.0)*8.0*dr + 1.0;
    float zr = pow(r, 8.0);
    z = zr*vec3(sin(th)*cos(ph), sin(th)*sin(ph), cos(th)) + p;
    trap = min(trap, dot(z,z));
  }
  return 0.5*log(r)*r/dr;
}
void main(){
  vec2 q = (uv*2.0-1.0) * vec2(res.x/res.y, 1.0);
  float a = t*0.25;
  vec3 ro = vec3(2.6*sin(a), 0.6*sin(t*0.13), 2.6*cos(a));
  vec3 ww = normalize(-ro);
  vec3 uu = normalize(cross(ww, vec3(0.0,1.0,0.0)));
  vec3 vv = cross(uu, ww);
  vec3 rd = normalize(q.x*uu + q.y*vv + 1.8*ww);
  float tot = 0.0; float trap = 0.0; float steps = 0.0;
  for(int i=0;i<160;i++){
    float d = de(ro + rd*tot, trap);
    if(d < 0.0005*tot || tot > 6.0) break;
    tot += d; steps += 1.0;
  }
  vec3 col = vec3(0.02,0.03,0.05) + vec3(0.0,0.05,0.02)*(1.0-uv.y);
  if(tot < 6.0){
    float glow = steps/160.0;
    col = mix(vec3(0.49,1.0,0.42), vec3(0.3,0.79,0.94), clamp(trap*0.4,0.0,1.0)) * (1.0-glow*0.8) + glow*0.2;
  }
  gl_FragColor = vec4(col,1.0);
}
"""


def _gl_lib():
    import ctypes.util
    if IS_WIN:
        gl = ctypes.WinDLL("opengl32")
    else:
        gl = ctypes.CDLL(ctypes.util.find_library("GL") or "libGL.so.1")
    gl.glGetString.restype = ctypes.c_char_p
    gl.glGetString.argtypes = [ctypes.c_uint]
    gl.glViewport.argtypes = [ctypes.c_int] * 4
    gl.glBegin.argtypes = [ctypes.c_uint]
    gl.glVertex2f.argtypes = [ctypes.c_float, ctypes.c_float]
    gl.glReadPixels.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    return gl


def gpu_stress_main(argv):
    """Child process: python volt.py --gpu-stress SECONDS WIDTH HEIGHT. Prints one JSON line per second."""
    import hashlib
    os.environ["QT_QPA_UPDATE_IDLE_TIME"] = "0"
    try:
        seconds = float(argv[0]) if argv else 60.0
        width = int(argv[1]) if len(argv) > 1 else 1280
        height = int(argv[2]) if len(argv) > 2 else 720
    except ValueError:
        seconds, width, height = 60.0, 1280, 720
    try:
        if QT_BACKEND == "PySide6":
            from PySide6.QtGui import QSurfaceFormat
            from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader, QOpenGLWindow
        else:
            from PyQt5.QtGui import QSurfaceFormat, QOpenGLShaderProgram, QOpenGLShader, QOpenGLWindow
        gl = _gl_lib()
    except Exception as e:
        print(json.dumps({"init": {"shader": False, "log": "OpenGL unavailable: %r" % e}}), flush=True)
        os._exit(3)

    def enum(cls, name, group):
        v = getattr(cls, name, None)
        return v if v is not None else getattr(getattr(cls, group), name)

    class StressWindow(QOpenGLWindow):
        def __init__(self):
            super().__init__()
            self.t0 = time.perf_counter()
            self.last = self.t0
            self.frames = 0
            self.win_frames = 0
            self.ref = None
            self.errs = 0
            self.checks = 0
            self.prog = None
            self.fail = False

        def initializeGL(self):
            info = {"renderer": (gl.glGetString(0x1F01) or b"").decode("utf-8", "replace"),
                    "vendor": (gl.glGetString(0x1F00) or b"").decode("utf-8", "replace"),
                    "version": (gl.glGetString(0x1F02) or b"").decode("utf-8", "replace"), "qt": QT_BACKEND}
            self.prog = QOpenGLShaderProgram()
            ok = (self.prog.addShaderFromSourceCode(enum(QOpenGLShader, "Vertex", "ShaderTypeBit"), GPU_VS) and
                  self.prog.addShaderFromSourceCode(enum(QOpenGLShader, "Fragment", "ShaderTypeBit"), GPU_FS) and
                  self.prog.link())
            info["shader"] = bool(ok)
            info["log"] = (self.prog.log() or "")[:400]
            print(json.dumps({"init": info}), flush=True)
            self.fail = not ok

        def uniform(self, name, *vals):
            loc = self.prog.uniformLocation(name)
            vals = [float(v) for v in vals]
            for fn in (("setUniformValue1f", "setUniformValue") if len(vals) == 1 else ("setUniformValue2f", "setUniformValue")):
                f = getattr(self.prog, fn, None)
                if f is None:
                    continue
                try:
                    f(loc, *vals)
                    return
                except TypeError:
                    continue

        def quad(self):
            gl.glBegin(7)                       # GL_QUADS: 4 vertices per frame, the fragment shader does the work
            gl.glVertex2f(-1.0, -1.0)
            gl.glVertex2f(1.0, -1.0)
            gl.glVertex2f(1.0, 1.0)
            gl.glVertex2f(-1.0, 1.0)
            gl.glEnd()

        def finish(self):
            print(json.dumps({"done": True, "frames": self.frames, "err": self.errs, "checks": self.checks}), flush=True)
            os._exit(0)

        def keyPressEvent(self, e):
            if e.key() == Qt.Key_Escape:
                self.finish()

        def paintGL(self):
            if self.fail:
                os._exit(4)
            dpr = self.devicePixelRatio()
            w, h = max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr))
            now = time.perf_counter()
            self.prog.bind()
            if self.frames % 90 == 0:
                gl.glViewport(0, 0, 96, 96)     # fixed frame, must come back pixel-identical every time
                self.uniform("t", 1.0)
                self.uniform("res", 96.0, 96.0)
                self.quad()
                buf = (ctypes.c_ubyte * (96 * 96 * 4))()
                gl.glReadPixels(0, 0, 96, 96, 0x1908, 0x1401, buf)
                digest = hashlib.md5(bytes(buf)).hexdigest()
                self.checks += 1
                if self.ref is None:
                    self.ref = digest
                elif digest != self.ref:
                    self.errs += 1
            gl.glViewport(0, 0, w, h)
            self.uniform("t", now - self.t0)
            self.uniform("res", float(w), float(h))
            self.quad()
            self.prog.release()
            self.frames += 1
            self.win_frames += 1
            if now - self.last >= 1.0:
                fps = self.win_frames / (now - self.last)
                print(json.dumps({"fps": round(fps, 1), "frames": self.frames, "err": self.errs, "checks": self.checks,
                                  "t": round(now - self.t0, 1)}), flush=True)
                self.setTitle("VOLT GPU STRESS  |  %.0f fps  |  %ds left  |  ESC stops" % (fps, max(0, seconds - (now - self.t0))))
                self.last = now
                self.win_frames = 0
            if now - self.t0 >= seconds:
                self.finish()
            self.update()

    fmt_ = QSurfaceFormat()
    fmt_.setSwapInterval(0)
    fmt_.setDepthBufferSize(0)
    QSurfaceFormat.setDefaultFormat(fmt_)
    try:
        QApplication.setAttribute(Qt.AA_UseDesktopOpenGL)
    except Exception:
        pass
    app = QApplication.instance() or QApplication([sys.argv[0]])
    win = StressWindow()
    win.resize(width, height)
    win.setTitle("VOLT GPU STRESS")
    win.show()
    (app.exec if QT_BACKEND == "PySide6" else app.exec_)()
    print(json.dumps({"done": True, "frames": win.frames, "err": win.errs, "checks": win.checks}), flush=True)
    os._exit(0)


class GpuChild:
    """Runs the shader stress in its own process: a driver reset (TDR) or a crash there cannot take VOLT down, and
    the process can be pointed at the discrete GPU (Windows GPU preference for python.exe + Optimus hint)."""

    def __init__(self, seconds, size=(1280, 720)):
        self.info, self.last, self.tail = {}, {}, []
        self.dead, self.proc, self.pref_fix = False, None, None
        exe = sys.executable
        if IS_WIN and not DRY_RUN:
            try:
                f = GpuPrefFix(exe, pref=2, name="python.exe (VOLT GPU stress)")
                if not f.is_applied():
                    f.apply()
                    self.pref_fix = f
            except Exception as e:
                log("gpu pref for python: %s" % e)
        env = dict(os.environ)
        env["SHIM_MCCOMPAT"] = "0x800000001"          # NVIDIA Optimus: prefer the discrete GPU for this process
        env["QT_QPA_UPDATE_IDLE_TIME"] = "0"          # Qt waits 5 ms between update() calls by default
        args = [exe, os.path.abspath(__file__), "--gpu-stress", str(int(seconds)), str(size[0]), str(size[1])]
        if QT_BACKEND == "PyQt5":
            args.append("--qt5")
        try:
            self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                                         cwd=BASE_DIR, bufsize=1, creationflags=CREATE_NO_WINDOW)
            threading.Thread(target=self._reader, daemon=True).start()
        except OSError as e:
            self.dead = True
            self.tail.append(str(e))

    def _reader(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line.startswith("{"):
                    if line:
                        self.tail = (self.tail + [line])[-8:]
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if "init" in d:
                    self.info = d["init"]
                elif "done" in d:
                    self.last.update(d)
                else:
                    self.last = d
        except Exception as e:
            self.tail.append(repr(e))
        self.dead = True

    def read(self):
        return dict(self.last)

    def error_text(self):
        if self.info and not self.info.get("shader", True):
            return self.info.get("log") or "shader failed"
        return " | ".join(self.tail[-3:])

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(4)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        if self.pref_fix:
            try:
                self.pref_fix.revert()
            except Exception as e:
                log("gpu pref restore: %s" % e)
            self.pref_fix = None


def _lower_priority(pid):
    if not psutil:
        return
    try:
        p = psutil.Process(pid)
        p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if IS_WIN else 10)
    except Exception:
        pass


def load_stress():
    return read_json(STRESS_FILE, [])


def save_stress(rec):
    items = load_stress()
    items.append(rec)
    write_json(STRESS_FILE, items[-25:])


def latest_stress(max_age_days=45):
    items = load_stress()
    for r in reversed(items):
        try:
            age = (datetime.now() - datetime.strptime(r.get("when", ""), "%Y-%m-%d %H:%M")).days
        except ValueError:
            age = 0
        if age <= max_age_days:
            return r
    return None


def run_stress(kind, seconds, tick=None, note=None, stop=None, ram_mb=None, gpu_size=(1280, 720), save=True):
    """Runs one stress test, returns (and saves) its record. tick(sample) is called once per second."""
    tick = tick or (lambda s: None)
    note = note or (lambda m: None)
    stop = stop or (lambda: False)
    seconds = max(5, int(seconds))
    if DEMO:
        rec = demo_stress_record(kind, seconds, tick=tick, stop=stop)
        if save:
            save_stress(rec)
        return rec
    use_np = numpy_available()
    ncpu = os.cpu_count() or 4
    want_cpu, want_ram, want_gpu = kind in ("cpu", "combo", "full"), kind in ("ram", "full"), kind in ("gpu", "combo", "full")
    cpu_workers = max(1, ncpu - (2 if want_ram else 0)) if want_cpu else 0
    ram_workers = min(4, max(1, ncpu // 4)) if want_ram else 0
    total_mb = 0
    if want_ram:
        avail = psutil.virtual_memory().available if psutil else 4 * 1024 ** 3
        total_mb = int(ram_mb or min(avail * 0.55, 24 * 1024 ** 3) / (1024 ** 2))
        total_mb = max(64 * ram_workers, total_mb)
    rec = {"kind": kind, "seconds": seconds, "when": datetime.now().strftime("%Y-%m-%d %H:%M"), "numpy": use_np,
           "workers": cpu_workers, "ram_workers": ram_workers, "ram_mb": total_mb, "threads_mode": False,
           "samples": [], "notes": [], "hw": {"cpu": platform.processor()}}
    pdh = PdhQuery()
    nv = NvStream(1000) if NVSMI else None
    note(tr("st.idle"))
    idle = []
    for _ in range(2):
        time.sleep(1.0)
        s = perf_digest(pdh.collect()) if pdh.ok else {}
        s["cpu"] = psutil.cpu_percent(None) if psutil else None
        if nv:
            s.update(nv.read())
        s["phase"] = "idle"
        idle.append(s)
    rec["samples"].extend(idle)
    ctx = multiprocessing.get_context("spawn")
    stop_evt, q = ctx.Event(), ctx.Queue()
    procs = []
    note(tr("st.starting"))
    try:
        for i in range(cpu_workers):
            p = ctx.Process(target=_stress_cpu_worker, args=(i, stop_evt, q, seconds + 60, use_np), daemon=True)
            p.start()
            procs.append(p)
        for i in range(ram_workers):
            p = ctx.Process(target=_stress_ram_worker, args=(100 + i, stop_evt, q, total_mb // ram_workers, seconds + 60), daemon=True)
            p.start()
            procs.append(p)
        for p in procs:
            _lower_priority(p.pid)
    except Exception as e:
        log("stress processes failed, using threads: %r" % e)
        rec["notes"].append("threads: %r" % e)
        stop_evt.set()
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass
        import queue as _queue
        stop_evt, q, procs = threading.Event(), _queue.Queue(), []
        rec["threads_mode"] = True
        for i in range(cpu_workers):
            th = threading.Thread(target=_stress_cpu_worker, args=(i, stop_evt, q, seconds + 60, use_np), daemon=True)
            th.start()
            procs.append(th)
        for i in range(ram_workers):
            th = threading.Thread(target=_stress_ram_worker, args=(100 + i, stop_evt, q, total_mb // ram_workers, seconds + 60), daemon=True)
            th.start()
            procs.append(th)
    gpu = GpuChild(seconds + 20, gpu_size) if want_gpu else None
    errs = {"cpu": 0, "ram": 0, "gpu": 0}
    seen, exact_all, worker_errors = set(), True, []
    ram_alloc = {}
    t0 = time.time()
    i = 0
    gpu_warned = False
    try:
        while True:
            target = t0 + i + 1
            flops, ram_bytes = 0.0, 0
            while True:
                left = target - time.time()
                if left <= 0:
                    break
                try:
                    m = q.get(timeout=min(0.25, left))
                except Exception:
                    continue
                wid = m[0]
                if len(m) > 4:
                    worker_errors.append(m[4])
                    continue
                if m[1] is None:
                    continue
                seen.add(wid)
                if wid >= 100:
                    ram_bytes += m[1]
                    errs["ram"] += m[2]
                    ram_alloc[wid] = m[3]
                else:
                    flops += m[1]
                    errs["cpu"] += m[2]
                    exact_all = exact_all and bool(m[3])
            i += 1
            s = perf_digest(pdh.collect()) if pdh.ok else {}
            s["t"] = i
            s["cpu"] = psutil.cpu_percent(None) if psutil else None
            if cpu_workers:
                s["gflops"] = round(flops / 1e9, 2)
            if ram_workers:
                s["ram_gbs"] = round(ram_bytes / 1e9, 2)
            if nv:
                s.update(nv.read())
            if gpu:
                g = gpu.read()
                s["gpu_fps"] = g.get("fps")
                errs["gpu"] = int(g.get("err") or 0)
                if gpu.dead and not gpu_warned and i < seconds:
                    gpu_warned = True
                    msg = gpu.error_text()
                    rec["notes"].append("gpu child ended: %s" % msg)
                    note(tr("st.gpu_died", msg[:160]))
            s["errors"] = sum(errs.values())
            s["phase"] = "load" if i > 5 else "ramp"
            rec["samples"].append(s)
            tick(s)
            if stop() or i >= seconds:
                break
    finally:
        stop_evt.set()
        if gpu:
            gpu.stop()
        drain_until = time.time() + 1.5          # keep the pipes flowing so every worker can exit cleanly
        while time.time() < drain_until:
            try:
                q.get(timeout=0.1)
            except Exception:
                if not any(getattr(p, "is_alive", lambda: False)() for p in procs):
                    break
        for p in procs:
            try:
                p.join(3)
                if hasattr(p, "is_alive") and p.is_alive() and hasattr(p, "terminate"):
                    p.terminate()
            except Exception:
                pass
        pdh.close()
        if nv:
            nv.stop()
    rec["duration"] = i
    rec["stopped"] = bool(stop()) and i < seconds
    rec["errors"] = errs
    rec["exact"] = exact_all
    rec["workers_seen"] = len([w for w in seen if w < 100])
    rec["ram_tested_mb"] = sum(ram_alloc.values())
    rec["worker_errors"] = worker_errors[:5]
    rec["gpu_info"] = gpu.info if gpu else None
    rec["summary"] = stress_summary(rec)
    rec["verdicts"] = stress_verdicts(rec)
    if save:
        save_stress(rec)
    return rec


def _avg(vals):
    v = [x for x in vals if x is not None]
    return round(sum(v) / len(v), 2) if v else None


def stress_summary(rec):
    samples = rec.get("samples") or []
    load = [s for s in samples if s.get("phase") == "load"]
    out = {"n": len(load)}
    idle = [s for s in samples if s.get("phase") == "idle"]
    for key in ("tz_max_c", "gpu_temp", "cpu_eff_mhz"):
        v = _avg([s.get(key) for s in idle])
        if v is not None:
            out[key + "_idle"] = v
    if not load:
        return out
    k = max(3, len(load) // 5)
    early, late = load[:k], load[-k:]
    for key in ("cpu_eff_mhz", "cpu_eff_p_mhz", "gflops", "ram_gbs", "gpu_clock", "gpu_power", "gpu_fps", "gpu_temp", "tz_max_c"):
        e, l = _avg([s.get(key) for s in early]), _avg([s.get(key) for s in late])
        if e is not None:
            out[key + "_early"] = e
        if l is not None:
            out[key + "_late"] = l
        if e and l and key not in ("gpu_temp", "tz_max_c"):
            out[key + "_drop"] = round(100.0 * (e - l) / e, 1)
    for key in ("cpu", "cpu_util", "cpu_limit_pct", "gpu_util", "gpu_power", "gflops", "ram_gbs", "cpu_eff_mhz", "cpu_eff_p_mhz",
                "gpu_clock", "gpu_fps", "dpc_pct"):
        v = _avg([s.get(key) for s in load])
        if v is not None:
            out[key + "_avg"] = v
    for key in ("tz_max_c", "gpu_temp", "cpu_eff_max_mhz", "gpu_power", "gpu_clock"):
        vals = [s.get(key) for s in load if s.get(key) is not None]
        if vals:
            out[key + "_max"] = max(vals)
    tz = [s.get("tz_max_c") for s in samples if s.get("tz_max_c") is not None]
    out["tz_static"] = bool(tz) and (max(tz) - min(tz) < 0.5)
    pas = [s.get("tz_passive_min") for s in load if s.get("tz_passive_min") is not None]
    out["tz_passive_min"] = min(pas) if pas else None
    rs = [int(s["gpu_reasons"]) for s in load if s.get("gpu_reasons") is not None]
    if rs:
        out["gpu_power_cap_pct"] = int(round(100.0 * sum(1 for r in rs if r & 0x4) / len(rs)))
        out["gpu_thermal_pct"] = int(round(100.0 * sum(1 for r in rs if r & 0x60) / len(rs)))
        out["gpu_hw_slow_pct"] = int(round(100.0 * sum(1 for r in rs if r & 0x88) / len(rs)))
    err = rec.get("errors") or {}
    out["cpu_errors"], out["ram_errors"], out["gpu_errors"] = int(err.get("cpu", 0)), int(err.get("ram", 0)), int(err.get("gpu", 0))
    return out


def gpu_renderer_is_discrete(renderer):
    r = (renderer or "").lower()
    return any(x in r for x in ("nvidia", "geforce", "rtx", "gtx", "quadro", "radeon rx", "radeon pro", "arc a"))


def stress_verdicts(rec):
    s = rec.get("summary") or {}
    kind = rec.get("kind")
    v = {}
    errs = s.get("cpu_errors", 0) + s.get("ram_errors", 0) + s.get("gpu_errors", 0)
    v["stability"] = "fail" if errs else "pass"
    if kind in ("cpu", "combo", "full"):
        drop = s.get("cpu_eff_p_mhz_drop", s.get("cpu_eff_mhz_drop", s.get("gflops_drop")))
        lim = s.get("cpu_limit_pct_avg")
        if drop is None and lim is None:
            v["cpu"] = "na"
        elif (drop or 0) > 15 or (lim is not None and lim < 80):
            v["cpu"] = "heavy"
        elif (drop or 0) > 5 or (lim is not None and lim < 95):
            v["cpu"] = "mild"
        else:
            v["cpu"] = "none"
        if s.get("tz_passive_min") is not None and s["tz_passive_min"] < 100:
            v["cpu_acpi_throttle"] = True
        if s.get("tz_max_c_max") and not s.get("tz_static") and s["tz_max_c_max"] >= 95:
            v["cpu_hot"] = True
    if kind in ("gpu", "combo", "full"):
        info = rec.get("gpu_info") or {}
        util = s.get("gpu_util_avg")
        if not info or not info.get("shader", True):
            v["gpu"] = "na"
        elif NVSMI and not gpu_renderer_is_discrete(info.get("renderer")):
            v["gpu"] = "igpu"
        elif util is not None and util < 40:
            v["gpu"] = "igpu" if not gpu_renderer_is_discrete(info.get("renderer")) else "low"
        elif (s.get("gpu_thermal_pct") or 0) >= 10 or (s.get("gpu_hw_slow_pct") or 0) >= 10:
            v["gpu"] = "thermal"
        elif (s.get("gpu_power_cap_pct") or 0) >= 50:
            v["gpu"] = "power"
        elif (s.get("gpu_clock_drop") or 0) > 8:
            v["gpu"] = "drop"
        else:
            v["gpu"] = "ok"
        if s.get("gpu_temp_max") and s["gpu_temp_max"] >= 87:
            v["gpu_hot"] = True
    return v


def demo_stress_record(kind="combo", seconds=180, tick=None, stop=None, fast=True):
    """Plausible numbers for a 14700K + RTX 4070 on air: a turbo budget that ends, a GPU that sits on its power cap."""
    import random
    rnd = random.Random(11)
    rec = {"kind": kind, "seconds": seconds, "when": datetime.now().strftime("%Y-%m-%d %H:%M"), "numpy": True, "workers": 28,
           "ram_workers": 4 if kind in ("ram", "full") else 0, "ram_mb": 16384 if kind in ("ram", "full") else 0, "threads_mode": False,
           "samples": [], "notes": [], "demo": True, "hw": {"cpu": "Intel(R) Core(TM) i7-14700K"}}
    want_cpu, want_ram, want_gpu = kind in ("cpu", "combo", "full"), kind in ("ram", "full"), kind in ("gpu", "combo", "full")
    for i in range(2):
        rec["samples"].append({"phase": "idle", "cpu": 4.0, "cpu_eff_mhz": 1400, "tz_max_c": 41.0, "gpu_temp": 38.0, "gpu_clock": 210})
    for i in range(1, seconds + 1):
        if stop and stop():
            break
        f = min(1.0, i / 90.0)
        s = {"t": i, "phase": "load" if i > 5 else "ramp", "cpu": 100.0 if want_cpu else 12.0 + rnd.uniform(0, 4)}
        if want_cpu:
            eff = 5300 - 900 * f + rnd.uniform(-40, 40)
            s.update({"cpu_eff_mhz": int(eff - 700), "cpu_eff_p_mhz": int(eff), "cpu_eff_max_mhz": int(eff + 200),
                      "cpu_limit_pct": round(100 - 16 * f + rnd.uniform(-1, 1), 1), "gflops": round(610 - 95 * f + rnd.uniform(-6, 6), 1),
                      "tz_max_c": round(58 + 41 * f + rnd.uniform(-0.6, 0.6), 1), "tz_passive_min": 100.0 if f < 0.85 else 92.0})
        if want_ram:
            s["ram_gbs"] = round(18.5 + rnd.uniform(-0.8, 0.8), 2)
        if want_gpu:
            s.update({"gpu_util": 99.0, "gpu_temp": round(52 + 22 * f + rnd.uniform(-0.5, 0.5), 1), "gpu_clock": int(2745 - 90 * f + rnd.uniform(-15, 15)),
                      "gpu_power": round(199 + rnd.uniform(-2, 1), 1), "gpu_power_limit": 200.0, "gpu_reasons": 0x4 if i % 5 else 0x0,
                      "gpu_fps": round(212 - 8 * f + rnd.uniform(-2, 2), 1)})
        s["errors"] = 0
        rec["samples"].append(s)
        if tick:
            tick(s)
            if not fast:
                time.sleep(1.0)
            else:
                time.sleep(0.015)
    rec["duration"] = len([s for s in rec["samples"] if s.get("phase") != "idle"])
    rec["stopped"] = False
    rec["errors"] = {"cpu": 0, "ram": 0, "gpu": 0}
    rec["exact"] = True
    rec["workers_seen"] = 28 if want_cpu else 0
    rec["ram_tested_mb"] = 16384 if want_ram else 0
    rec["worker_errors"] = []
    rec["gpu_info"] = {"renderer": "NVIDIA GeForce RTX 4070/PCIe/SSE2", "vendor": "NVIDIA Corporation", "shader": True} if want_gpu else None
    rec["summary"] = stress_summary(rec)
    rec["verdicts"] = stress_verdicts(rec)
    return rec


# ---------------------------------------------------------------------------
# Cleaner (the CCleaner part): junk analysis and removal, recycle bin, disk
# analyzer. Nothing is deleted before ANALYZE shows what would go. The walker
# never follows symlinks or junctions, never leaves the target folder, skips
# files in use, and every root is checked against a list of protected folders.
# ---------------------------------------------------------------------------
import fnmatch as _fnmatch

CLEAN_GROUPS = ["windows", "browsers", "apps", "gpu", "dev"]
CHROMIUM = {"chrome": (r"%LOCALAPPDATA%\Google\Chrome\User Data", "chrome.exe"),
            "edge": (r"%LOCALAPPDATA%\Microsoft\Edge\User Data", "msedge.exe"),
            "brave": (r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data", "brave.exe")}
OPERA = {"opera": ("Opera Stable", "opera.exe"), "operagx": ("Opera GX Stable", "opera.exe")}
BROWSER_PROCS = ["chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "firefox.exe"]


def _t(root, pattern="*", recursive=True):
    return (os.path.normpath(os.path.expandvars(root)), pattern, recursive)


def _temp_target():
    """%TEMP% comes from the environment: only trusted when it really looks like a temp folder."""
    p = os.path.normpath(os.path.expandvars("%TEMP%"))
    if "%" in p or os.path.basename(p).lower() not in ("temp", "tmp"):
        log("user_temp skipped: TEMP=%r does not look like a temp folder" % p)
        return []
    return [_t(p)]


def _chromium_profiles(ud):
    try:
        names = os.listdir(ud)
    except OSError:
        return []
    return [os.path.join(ud, n) for n in names
            if (n == "Default" or n.startswith("Profile ") or n == "Guest Profile") and os.path.isdir(os.path.join(ud, n))]


def _chromium_cache(ud_raw):
    ud = os.path.expandvars(ud_raw)
    out = []
    for p in _chromium_profiles(ud):
        for sub in ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"):
            out.append(_t(os.path.join(p, sub)))
    for sub in ("ShaderCache", "GrShaderCache", "GraphiteDawnCache", r"Crashpad\reports"):
        out.append(_t(os.path.join(ud, sub)))
    return out


def _opera_cache(folder):
    out = []
    for base in (r"%LOCALAPPDATA%\Opera Software", r"%APPDATA%\Opera Software"):
        root = os.path.join(os.path.expandvars(base), folder)
        for sub in ("Cache", "Code Cache", "GPUCache", "ShaderCache"):
            out.append(_t(os.path.join(root, sub)))
    return out


def _firefox_profiles(kind):
    base = os.path.expandvars(r"%LOCALAPPDATA%\Mozilla\Firefox\Profiles" if kind == "local" else r"%APPDATA%\Mozilla\Firefox\Profiles")
    try:
        return [os.path.join(base, n) for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))]
    except OSError:
        return []


def _firefox_cache():
    out = []
    for p in _firefox_profiles("local"):
        for sub in ("cache2", "startupCache", "thumbnails", "jumpListCache"):
            out.append(_t(os.path.join(p, sub)))
    return out


def _cookie_targets():
    out = []
    for ud_raw, _ in CHROMIUM.values():
        for p in _chromium_profiles(os.path.expandvars(ud_raw)):
            out.append(_t(os.path.join(p, "Network"), "Cookies*", False))
            out.append(_t(p, "Cookies*", False))
    for folder, _ in OPERA.values():
        root = os.path.join(os.path.expandvars(r"%APPDATA%\Opera Software"), folder)
        out.append(_t(os.path.join(root, "Network"), "Cookies*", False))
        out.append(_t(root, "Cookies*", False))
    for p in _firefox_profiles("roaming"):
        out.append(_t(p, "cookies.sqlite*", False))
    return out


def _history_targets():
    """Chromium keeps history apart from bookmarks, so it can go. Firefox keeps both in places.sqlite: not touched."""
    out = []
    for ud_raw, _ in CHROMIUM.values():
        for p in _chromium_profiles(os.path.expandvars(ud_raw)):
            for pat in ("History", "History-journal", "Visited Links", "Top Sites", "Top Sites-journal"):
                out.append(_t(p, pat, False))
    for folder, _ in OPERA.values():
        root = os.path.join(os.path.expandvars(r"%APPDATA%\Opera Software"), folder)
        for pat in ("History", "History-journal", "Visited Links"):
            out.append(_t(root, pat, False))
    return out


def _steam_web():
    out = [_t(r"%LOCALAPPDATA%\Steam\htmlcache")]
    root = _steam_root()
    if root:
        out += [_t(os.path.join(root, "appcache", "httpcache")), _t(os.path.join(root, "logs")), _t(os.path.join(root, "dumps"))]
    return out


def _steam_shader():
    root = _steam_root()
    if not root:
        return []
    libs = [root]
    try:
        with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "r", encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                if p.lower() not in [x.lower() for x in libs]:
                    libs.append(p)
    except OSError:
        pass
    return [_t(os.path.join(lib, "steamapps", "shadercache")) for lib in libs]


def _conda_pkgs():
    out = []
    for base in (os.path.expandvars(r"%USERPROFILE%\anaconda3"), os.path.expandvars(r"%USERPROFILE%\miniconda3"),
                 os.path.expandvars(r"%LOCALAPPDATA%\anaconda3"), r"C:\ProgramData\anaconda3", r"C:\ProgramData\miniconda3"):
        pk = os.path.join(base, "pkgs")
        if os.path.isdir(pk):
            out += [_t(pk, "*.tar.bz2", False), _t(pk, "*.conda", False)]
    return out


# id, group, default-checked, flags. Everything here is a cache, a log, a leftover installer or a crash dump.
CLEAN_ITEMS = [
    {"id": "user_temp", "group": "windows", "default": True, "min_age_h": 24, "targets": lambda: _temp_target()},
    {"id": "win_temp", "group": "windows", "default": True, "min_age_h": 24, "admin": True, "targets": lambda: [_t(r"%SystemRoot%\Temp")]},
    {"id": "wu_cache", "group": "windows", "default": True, "admin": True, "min_age_h": 24,
     "targets": lambda: [_t(r"%SystemRoot%\SoftwareDistribution\Download")]},
    {"id": "do_cache", "group": "windows", "default": True, "admin": True, "special": "delivery_opt", "min_age_h": 24,
     "targets": lambda: [_t(r"%SystemRoot%\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache")]},
    {"id": "wer", "group": "windows", "default": True,
     "targets": lambda: [_t(r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportArchive"), _t(r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportQueue"),
                         _t(r"%LOCALAPPDATA%\Microsoft\Windows\WER")]},
    {"id": "dumps", "group": "windows", "default": True, "admin": True,
     "targets": lambda: [_t(r"%SystemRoot%\Minidump", "*.dmp"), _t(r"%SystemRoot%", "MEMORY.DMP", False), _t(r"%LOCALAPPDATA%\CrashDumps", "*.dmp")]},
    {"id": "thumbs", "group": "windows", "default": False,
     "targets": lambda: [_t(r"%LOCALAPPDATA%\Microsoft\Windows\Explorer", "thumbcache_*.db", False)]},
    {"id": "win_logs", "group": "windows", "default": False, "admin": True, "min_age_h": 168,
     "targets": lambda: [_t(r"%SystemRoot%\Logs", "*.log"), _t(r"%SystemRoot%\Logs", "*.etl")]},
    {"id": "recycle", "group": "windows", "default": True, "special": "recycle", "targets": lambda: []},
    {"id": "chrome", "group": "browsers", "default": True, "procs": ["chrome.exe"], "targets": lambda: _chromium_cache(CHROMIUM["chrome"][0])},
    {"id": "edge", "group": "browsers", "default": True, "procs": ["msedge.exe"], "targets": lambda: _chromium_cache(CHROMIUM["edge"][0])},
    {"id": "brave", "group": "browsers", "default": True, "procs": ["brave.exe"], "targets": lambda: _chromium_cache(CHROMIUM["brave"][0])},
    {"id": "opera", "group": "browsers", "default": True, "procs": ["opera.exe"],
     "targets": lambda: _opera_cache("Opera Stable") + _opera_cache("Opera GX Stable")},
    {"id": "firefox", "group": "browsers", "default": True, "procs": ["firefox.exe"], "targets": _firefox_cache},
    {"id": "cookies", "group": "browsers", "default": False, "privacy": True, "closed": True, "procs": BROWSER_PROCS, "targets": _cookie_targets},
    {"id": "history", "group": "browsers", "default": False, "privacy": True, "closed": True, "procs": BROWSER_PROCS, "targets": _history_targets},
    {"id": "discord", "group": "apps", "default": True, "procs": ["discord.exe"],
     "targets": lambda: [_t(r"%APPDATA%\discord\Cache"), _t(r"%APPDATA%\discord\Code Cache"), _t(r"%APPDATA%\discord\GPUCache")]},
    {"id": "steam", "group": "apps", "default": True, "procs": ["steam.exe", "steamwebhelper.exe"], "targets": _steam_web},
    {"id": "epic", "group": "apps", "default": True, "procs": ["epicgameslauncher.exe"],
     "targets": lambda: [_t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache"), _t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache_4147"),
                         _t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache_4430"), _t(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\Logs")]},
    {"id": "spotify", "group": "apps", "default": False, "procs": ["spotify.exe"], "targets": lambda: [_t(r"%LOCALAPPDATA%\Spotify\Data")]},
    {"id": "vscode", "group": "apps", "default": True, "procs": ["code.exe"],
     "targets": lambda: [_t(os.path.join(r"%APPDATA%\Code", s)) for s in ("Cache", "CachedData", "Code Cache", "GPUCache", "CachedExtensionVSIXs", "logs")]},
    {"id": "nv_installer", "group": "gpu", "default": True, "admin": True,
     "targets": lambda: [_t(r"%SystemDrive%\NVIDIA"), _t(r"%PROGRAMDATA%\NVIDIA Corporation\Downloader")]},
    {"id": "dx_cache", "group": "gpu", "default": False, "rebuild": True, "targets": lambda: [_t(r"%LOCALAPPDATA%\D3DSCache")]},
    {"id": "nv_cache", "group": "gpu", "default": False, "rebuild": True,
     "targets": lambda: [_t(r"%LOCALAPPDATA%\NVIDIA\DXCache"), _t(r"%LOCALAPPDATA%\NVIDIA\GLCache"), _t(r"%PROGRAMDATA%\NVIDIA Corporation\NV_Cache")]},
    {"id": "steam_shader", "group": "gpu", "default": False, "rebuild": True, "procs": ["steam.exe"], "targets": _steam_shader},
    {"id": "pip", "group": "dev", "default": True, "targets": lambda: [_t(r"%LOCALAPPDATA%\pip\Cache")]},
    {"id": "conda", "group": "dev", "default": True, "targets": _conda_pkgs},
    {"id": "npm", "group": "dev", "default": False, "targets": lambda: [_t(r"%LOCALAPPDATA%\npm-cache\_cacache")]},
]
CLEAN_BY_ID = {c["id"]: c for c in CLEAN_ITEMS}
CLEAN_DEFAULT = [c["id"] for c in CLEAN_ITEMS if c.get("default")]
DEMO_JUNK = {"user_temp": (1.9, 4210), "win_temp": (0.41, 388), "wu_cache": (2.3, 61), "do_cache": (1.1, 44), "wer": (0.12, 37),
             "dumps": (0.9, 6), "thumbs": (0.16, 9), "win_logs": (0.34, 150), "recycle": (0.62, 18), "chrome": (0.78, 5120),
             "edge": (0.21, 1402), "brave": (0.0, 0), "opera": (0.35, 2100), "firefox": (0.0, 0), "cookies": (0.004, 6),
             "history": (0.03, 8), "discord": (0.48, 902), "steam": (0.27, 3301), "epic": (0.19, 870), "spotify": (1.6, 312),
             "vscode": (0.22, 1840), "nv_installer": (1.4, 208), "dx_cache": (0.51, 96), "nv_cache": (0.33, 40),
             "steam_shader": (3.2, 540), "pip": (0.61, 2800), "conda": (2.2, 146), "npm": (0.0, 0)}


def clean_desc(cid):
    item = CLEAN_BY_ID.get(cid) or {}
    if item.get("group") == "browsers" and cid not in ("cookies", "history"):
        return tr("cl.desc.browser")
    if item.get("rebuild"):
        return tr("cl.desc.rebuild")
    return tr("cl.desc.%s" % cid)


def _is_reparse(entry):
    """True for symlinks AND Windows junctions/mount points (FILE_ATTRIBUTE_REPARSE_POINT)."""
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return True


def _canon(p):
    """Real, resolved, case-folded path: junctions, symlinks and 8.3 short names all collapse to one spelling."""
    try:
        p = os.path.realpath(os.path.abspath(p))
    except (OSError, ValueError):
        p = os.path.abspath(p)
    return os.path.normcase(os.path.normpath(p))


def _under(path, folder):
    """True when path is folder or inside it (both canonical)."""
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def _protected_roots():
    """(system_folders, user_data_folders). A cleaning root may live INSIDE a system folder (caches do) but may
    never be one or contain one. User data folders are off limits at any depth."""
    system, data = set(), set()
    for p in ("%SystemDrive%\\", "%SystemRoot%", r"%SystemRoot%\System32", "%USERPROFILE%", "%APPDATA%", "%LOCALAPPDATA%",
              "%PROGRAMDATA%", "%ProgramFiles%", "%ProgramFiles(x86)%", "%PUBLIC%", r"%SystemDrive%\Users"):
        x = os.path.expandvars(p)
        if "%" not in x:
            system.add(_canon(x))
    home = os.path.expanduser("~")
    system.add(_canon(home))
    for sub in ("Documents", "Desktop", "Downloads", "Pictures", "Videos", "Music", "OneDrive", "Saved Games", "Favorites",
                "Contacts", "Links", "Searches", "3D Objects"):
        data.add(_canon(os.path.join(home, sub)))
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        x = os.environ.get(var)
        if x:
            data.add(_canon(x))
    data.add(_canon(BASE_DIR))
    data.add(_canon(DATA_DIR))
    return system, data


def clean_root_allowed(root, pattern, recursive):
    """A recursive or wildcard target must be a real folder below the system folders, never a drive root, never a
    folder that contains a system folder, never inside user data or VOLT itself. Paths are resolved first, so a
    junction or a short name cannot sneak past. A single named file (MEMORY.DMP in the Windows folder) is fine."""
    if "%" in root or not os.path.isabs(root):
        return False
    r = _canon(root)
    single = not recursive and not any(ch in pattern for ch in "*?[")
    system, data = _protected_roots()
    if any(_under(r, d) or _under(d, r) for d in data):
        return False
    if single:
        return True
    if any(_under(s, r) for s in system):         # r is a system folder or an ancestor of one
        return False
    drive, rest = os.path.splitdrive(r)
    parts = [p for p in re.split(r"[\\/]", rest) if p]
    return len(parts) >= 1


def _age_s(st, now):
    """Seconds since the newest of modified and created (st_ctime is the creation time on Windows)."""
    return now - max(st.st_mtime, getattr(st, "st_ctime", st.st_mtime))


def _walk_files(root, pattern, recursive, min_age_s=0, stop=None):
    """(path, size) of files under root whose name matches pattern. Never follows links or junctions, never enters
    VOLT's own folders."""
    if not os.path.isdir(root):
        return
    now = time.time()
    pat = pattern.lower()
    skip = {_canon(BASE_DIR), _canon(DATA_DIR)}
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                if stop and stop():
                    return
                try:
                    if _is_reparse(e):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if recursive and os.path.normcase(os.path.normpath(e.path)) not in skip:
                            stack.append(e.path)
                        continue
                    if not _fnmatch.fnmatch(e.name.lower(), pat):
                        continue
                    st = e.stat(follow_symlinks=False)
                    if min_age_s and _age_s(st, now) < min_age_s:
                        continue
                    yield e.path, st.st_size
                except OSError:
                    continue


def _long(path):
    """Extended-length form on Windows so paths over 260 characters can still be deleted."""
    if IS_WIN and len(path) >= 240 and not path.startswith("\\\\?\\"):
        return "\\\\?\\" + os.path.abspath(path)
    return path


def _delete_file(path):
    """True only when the file is really gone afterwards."""
    p = _long(path)
    try:
        os.remove(p)
        return True
    except FileNotFoundError:
        return not os.path.lexists(p)
    except PermissionError:
        try:
            os.chmod(p, 0o666)
            os.remove(p)
            return True
        except OSError:
            return False
    except OSError:
        return False


def _prune_empty_dirs(root, min_age_s=0):
    """Removes folders left empty under root, deepest first. Never root itself, never through links, never a
    folder younger than min_age_s (an installer may have just created it)."""
    now = time.time()
    dirs, stack = [], [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if not _is_reparse(e) and e.is_dir(follow_symlinks=False):
                            dirs.append(e.path)
                            stack.append(e.path)
                    except OSError:
                        continue
        except OSError:
            continue
    for d in reversed(dirs):
        try:
            if min_age_s and _age_s(os.stat(d), now) < min_age_s:
                continue
            if not os.listdir(d):
                os.rmdir(d)
        except OSError:
            continue


class _RBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def recycle_bin_info():
    if DEMO:
        return int(DEMO_JUNK["recycle"][0] * 1024 ** 3), DEMO_JUNK["recycle"][1]
    if not IS_WIN:
        return 0, 0
    try:
        info = _RBINFO()
        info.cbSize = ctypes.sizeof(info)
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except Exception as e:
        log("recycle bin query: %r" % e)
    return 0, 0


def recycle_bin_empty():
    if DRY_RUN:
        return True
    try:
        rc = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)   # no confirm, no progress, no sound
        return rc == 0 or recycle_bin_info()[0] == 0
    except Exception as e:
        log("recycle bin empty: %r" % e)
        return False


def iter_procs(attrs):
    """psutil.process_iter that never raises: when the system process query itself fails, VOLT sees no processes."""
    if not psutil:
        return []
    try:
        return list(psutil.process_iter(attrs))
    except Exception as e:
        log("process list: %s" % e)
        return []


def running_process_names():
    names = set()
    for p in iter_procs(["name"]):
        try:
            if p.info["name"]:
                names.add(p.info["name"].lower())
        except Exception:
            continue
    return names


def clean_targets(item):
    try:
        return [t for t in item["targets"]() if clean_root_allowed(*t)]
    except Exception as e:
        log("clean targets %s: %r" % (item["id"], e))
        return []


def clean_analyze(ids=None, progress=None, stop=None):
    """{id: {'bytes', 'files', 'running': [process names], 'admin_needed': bool}} for the selected items."""
    ids = ids or [c["id"] for c in CLEAN_ITEMS]
    running = running_process_names() if not DEMO else {"chrome.exe", "discord.exe", "steam.exe"}
    res = {}
    for cid in ids:
        item = CLEAN_BY_ID.get(cid)
        if not item:
            continue
        if progress:
            progress(tr("cl.item.%s" % cid))
        procs = [p for p in item.get("procs", []) if p.lower() in running]
        if DEMO:
            gb, n = DEMO_JUNK.get(cid, (0.0, 0))
            res[cid] = {"bytes": int(gb * 1024 ** 3), "files": n, "running": procs, "admin_needed": bool(item.get("admin")) and not ADMIN}
            continue
        if item.get("special") == "recycle":
            size, n = recycle_bin_info()
            res[cid] = {"bytes": size, "files": n, "running": [], "admin_needed": False}
            continue
        total = files = 0
        min_age = item.get("min_age_h", 0) * 3600
        for root, pat, rec in clean_targets(item):
            for _path, size in _walk_files(root, pat, rec, min_age, stop):
                total += size
                files += 1
        res[cid] = {"bytes": total, "files": files, "running": procs, "admin_needed": bool(item.get("admin")) and not ADMIN}
    return res


def clean_run(ids, progress=None, stop=None):
    """Deletes what clean_analyze() found for these ids. Files in use are skipped and counted.
    Dry run and demo only count."""
    running = running_process_names() if not DEMO else set()
    out = {"freed": 0, "deleted": 0, "skipped": 0, "items": {}, "when": datetime.now().strftime("%Y-%m-%d %H:%M")}
    for cid in ids:
        item = CLEAN_BY_ID.get(cid)
        if not item:
            continue
        if progress:
            progress(tr("cl.item.%s" % cid))
        r = {"freed": 0, "deleted": 0, "skipped": 0}
        if item.get("admin") and not ADMIN and not DRY_RUN:
            r["admin_skipped"] = True
            out["items"][cid] = r
            continue
        if item.get("closed") and any(p.lower() in running for p in item.get("procs", [])):
            r["closed_skipped"] = True
            out["items"][cid] = r
            continue
        if DEMO:
            gb, n = DEMO_JUNK.get(cid, (0.0, 0))
            r.update({"freed": int(gb * 1024 ** 3 * 0.93), "deleted": int(n * 0.93), "skipped": n - int(n * 0.93)})
        elif item.get("special") == "recycle":
            size, n = recycle_bin_info()
            if recycle_bin_empty():
                r.update({"freed": size, "deleted": n})
        else:
            if item.get("special") == "delivery_opt" and IS_WIN and not DRY_RUN:
                run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", "Delete-DeliveryOptimizationCache -Force"], 120)
            min_age = item.get("min_age_h", 0) * 3600
            for root, pat, rec in clean_targets(item):
                files = list(_walk_files(root, pat, rec, min_age, stop))
                for path, size in files:
                    if stop and stop():
                        break
                    if DRY_RUN or _delete_file(path):
                        r["freed"] += size
                        r["deleted"] += 1
                    else:
                        r["skipped"] += 1
                if not DRY_RUN and rec:
                    _prune_empty_dirs(root, min_age)
        out["items"][cid] = r
        out["freed"] += r["freed"]
        out["deleted"] += r["deleted"]
        out["skipped"] += r["skipped"]
    logs = read_json(CLEAN_LOG_FILE, [])
    logs.append({"when": out["when"], "freed": out["freed"], "deleted": out["deleted"], "skipped": out["skipped"],
                 "ids": list(ids), "dry": DRY_RUN})
    write_json(CLEAN_LOG_FILE, logs[-100:])
    log("clean: %d files, %.1f MB freed, %d skipped%s" % (out["deleted"], out["freed"] / 1048576.0, out["skipped"], " (dry run)" if DRY_RUN else ""))
    return out


def dism_cleanup(progress=None):
    """Windows component store cleanup (the safe DISM one: superseded components only, no /ResetBase)."""
    if DRY_RUN:
        time.sleep(0.5)
        return True, "simulated"
    if not ADMIN:
        return False, tr("ui.admin_req")
    rc, out, err = run_cmd(["Dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"], 3600)
    return rc == 0, ((out or "") + (err or "")).strip()[-300:]


def fmt_bytes(n):
    if n is None:
        return tr("ui.na")
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024.0 or unit == "TB":
            return ("%.0f %s" if unit in ("B", "KB") else "%.1f %s") % (n, unit)
        n /= 1024.0
    return "%.1f TB" % n


# ---- disk analyzer --------------------------------------------------------------
def disk_scan(root, progress=None, stop=None, top_n=40):
    """Size of every first-level folder under root and the largest files, without following junctions."""
    import heapq
    root = os.path.normpath(root)
    if DEMO:
        kids = [(os.path.join(root, n), int(g * 1024 ** 3), f) for n, g, f in
                (("AppData", 61.2, 402113), ("Documents", 38.5, 21004), ("Videos", 122.8, 311), ("Downloads", 47.1, 1830),
                 ("anaconda3", 9.4, 188240), ("Pictures", 12.9, 9321), ("OneDrive", 5.2, 2201), (".cache", 3.1, 8120))]
        big = [(int(g * 1024 ** 3), os.path.join(root, p)) for g, p in
               ((38.2, r"Videos\ranked_match_4k.mp4"), (22.9, r"Videos\clip_2026-08-01.mp4"), (9.8, r"Downloads\Win11_25H2.iso"),
                (6.1, r"Downloads\CS2_demos.zip"), (4.4, r"AppData\Local\Temp\driver_installer.exe"))]
        return {"root": root, "total": sum(k[1] for k in kids), "files": sum(k[2] for k in kids), "children": kids,
                "largest": big, "complete": True}
    total = files = 0
    child = {}
    big = []
    stack = [(root, None)]
    stopped = False
    while stack and not stopped:
        d, top = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                if stop and stop():
                    stopped = True
                    break
                try:
                    if _is_reparse(e):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append((e.path, top or e.path))
                        continue
                    sz = e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                total += sz
                files += 1
                c = child.setdefault(top or "<files>", [0, 0])
                c[0] += sz
                c[1] += 1
                if len(big) < top_n:
                    heapq.heappush(big, (sz, e.path))
                elif sz > big[0][0]:
                    heapq.heapreplace(big, (sz, e.path))
                if progress and files % 5000 == 0:
                    progress(files, total)
    kids = sorted(((p if p != "<files>" else root, v[0], v[1]) for p, v in child.items()), key=lambda x: -x[1])
    return {"root": root, "total": total, "files": files, "children": kids[:80], "largest": sorted(big, reverse=True),
            "complete": not stopped}


# ---------------------------------------------------------------------------
# Analysis and recommendations
# ---------------------------------------------------------------------------
def bottleneck(run):
    ss = run.get("sensors_summary") or {}
    gpu = ss.get("gpu_util_avg")
    cpu = ss.get("cpu_avg")
    if gpu is None:
        return "unknown", tr("ana.unknown_d")
    cpu_i = int(round(cpu or 0))
    gpu_i = int(round(gpu))
    if gpu >= 90:
        return "gpu", tr("ana.gpu_bound_d", gpu_i)
    if gpu < 80:
        return "cpu", tr("ana.cpu_bound_d", gpu_i, cpu_i)
    return "balanced", tr("ana.balanced_d", gpu_i, cpu_i)


def _rec(key, sev, *why_args):
    return {"key": key, "sev": sev, "title": tr("rec.%s.t" % key), "why": tr("rec.%s.y" % key, *why_args),
            "how": tr("rec.%s.h" % key), "gain": tr("rec.%s.g" % key)}


def recommendations(run, hw, states):
    recs = []
    st = (run or {}).get("stats") or {}
    ss = (run or {}).get("sensors_summary") or {}
    rhw = (run or {}).get("hw") or hw

    laptop = bool(hw.get("laptop"))
    if laptop:
        recs.append(_rec("laptop", "med", hw.get("board") or hw.get("cpu") or ""))
    if not laptop and hw.get("ram_speed") and hw.get("ram_rated") and hw["ram_speed"] < hw["ram_rated"] - 100:
        recs.append(_rec("xmp", "high", hw["ram_speed"], hw["ram_rated"]))
    if hw.get("gen") == "13_14":
        recs.append(_rec("raptor", "med", hw.get("cpu", "")))

    if run and run.get("type") != "synthetic":
        kind, _ = bottleneck(run)
        if kind == "cpu":
            recs.append(_rec("cpu_bound", "high", int(round(ss.get("gpu_util_avg") or 0)), int(round(ss.get("cpu_avg") or 0))))
        elif kind == "gpu":
            recs.append(_rec("gpu_bound", "high", int(round(ss.get("gpu_util_avg") or 0))))
        pav, plim, pclk, pmax = ss.get("gpu_power_avg"), ss.get("gpu_power_limit"), ss.get("gpu_clock_avg"), rhw.get("gpu_max_clock")
        if pav and plim and pclk and pmax and pav >= 0.93 * plim and pclk < pmax - 100:
            recs.append(_rec("gpu_power", "med", int(pav), int(plim), int(pmax - pclk)))
        if ss.get("gpu_temp_max") and ss["gpu_temp_max"] >= 83:
            recs.append(_rec("gpu_hot", "med", int(ss["gpu_temp_max"])))
        if ss.get("cpu_temp_max") and ss["cpu_temp_max"] >= 90:
            recs.append(_rec("cpu_hot", "med", int(ss["cpu_temp_max"])))
        spm = st.get("stutters_per_min")
        cons = st.get("consistency")
        if (spm is not None and spm >= 3) or (cons is not None and cons < 50):
            recs.append(_rec("stutter", "high", int(spm or 0), int(cons or 0)))
        avg = st.get("avg_fps")
        hz = rhw.get("refresh_hz")
        if avg and hz:
            gu = ss.get("gpu_util_avg")
            if avg > hz * 1.3 and gu is not None and gu >= 90:
                recs.append(_rec("cap", "med", int(avg), int(hz), int(gu)))
            elif avg < hz:
                recs.append(_rec("refresh", "med", int(avg), int(hz)))

    missing = [TWEAK_BY_ID[i] for i in SAFE_SET if not states.get(i)]
    if missing:
        names = ", ".join(t.name() for t in missing)
        r = _rec("tweak", "low", names)
        r["title"] = tr("rec.tweak.t", names)
        r["why"] = tr("rec.tweak.y", tr("ev.measured").lower())
        recs.append(r)
    if hw.get("anticheat"):
        recs.append(_rec("anticheat", "low", ", ".join(hw["anticheat"])))
    if run and run.get("type") != "synthetic" and not any(r["sev"] in ("high", "med") for r in recs):
        recs.insert(0, _rec("good", "low", int(st.get("consistency") or 0), int(st.get("stutters_per_min") or 0)))
    order = {"high": 0, "med": 1, "low": 2}
    recs.sort(key=lambda r: order[r["sev"]])
    return recs


def compare_runs(a, b):
    """Returns list of (metric_key, value_a, value_b, delta_pct or None)."""
    keys = [("ana.kpi.avg", "avg_fps"), ("ana.kpi.low1", "low1"), ("ana.kpi.low01", "low01"),
            ("ana.kpi.p99", "ft_p99"), ("ana.kpi.stut", "stutters_per_min"), ("ana.kpi.cons", "consistency")]
    out = []
    sa, sb = a.get("stats") or {}, b.get("stats") or {}
    for label, k in keys:
        va, vb = sa.get(k), sb.get(k)
        d = None
        if va is not None and vb not in (None, 0):
            d = round(100.0 * (va - vb) / vb, 1)
        out.append((label, va, vb, d))
    return out


# ---------------------------------------------------------------------------
# Full scan, PC score and the fix list. The scan only measures; build_fixes()
# turns the measurements into ranked fixes, each carrying the evidence behind
# it and, when one exists, a reversible one-click action. Text is translated
# when it is shown, so a saved scan follows the language switch.
# ---------------------------------------------------------------------------
FIX_CATS = ["setup", "thermal", "background", "storage", "network", "latency"]
SCORE_WEIGHTS = {"setup": 30, "thermal": 20, "background": 20, "storage": 15, "network": 10, "latency": 5}
SEV_PENALTY = {"high": 30, "med": 15, "low": 6}
NO_SCORE_KEYS = {"autotune", "no_stress", "hvci", "oem", "oem_na", "services_opt", "hags", "hiberfil"}
SAFE_SERVICES = {"DiagTrack": "disabled", "dmwappushservice": "disabled", "RetailDemo": "disabled", "MapsBroker": "disabled",
                 "HpTouchpointAnalyticsService": "disabled", "NvTelemetryContainer": "disabled", "TrkWks": "manual"}
OPTIONAL_SERVICES = {"SysMain": "manual", "WSearch": "manual"}
SCAN_STEPS = ["hw", "power", "security", "latency", "background", "startup", "storage", "games", "network", "junk", "bench", "stress"]
AV_PATTERN = r"mcafee|norton|avast|avg |kaspersky|bitdefender|eset|webroot|trend micro|sophos|panda"


def load_scan():
    return read_json(SCAN_FILE, None)


def save_scan(scan):
    hist = read_json(SCAN_FILE, {}) or {}
    trail = (hist.get("history") or []) if isinstance(hist, dict) else []
    sc = scan.get("score") or {}
    trail.append({"when": scan.get("when"), "total": sc.get("total")})
    scan["history"] = trail[-30:]
    write_json(SCAN_FILE, scan)


def background_snapshot(seconds=2.0):
    """CPU share and RAM per process over a short idle window. VOLT and its children are left out."""
    if DEMO:
        top = [{"name": n, "pid": p, "cpu": c, "mem_mb": m} for n, p, c, m in
               (("MsMpEng.exe", 4120, 4.1, 310), ("chrome.exe", 9120, 2.6, 1820), ("SearchIndexer.exe", 6512, 1.9, 96),
                ("Discord.exe", 10432, 1.2, 540), ("OneDrive.exe", 7710, 0.8, 140), ("EpicGamesLauncher.exe", 11020, 0.6, 390))]
        return {"cpu_total": 11.4, "top_cpu": top, "top_mem": sorted(top, key=lambda r: -r["mem_mb"]), "ram_pct": 58.0,
                "ram_avail_gb": 13.4, "ram_total_gb": 31.8}
    out = {"top_cpu": [], "top_mem": []}
    if not psutil:
        return out
    mine = {os.getpid()}
    try:
        mine |= {c.pid for c in psutil.Process(os.getpid()).children(recursive=True)}
    except Exception:
        pass
    procs = []
    for p in iter_procs(["pid", "name"]):
        try:
            p.cpu_percent(None)
            procs.append(p)
        except Exception:
            continue
    psutil.cpu_percent(None)
    time.sleep(seconds)
    total = psutil.cpu_percent(None)
    ncpu = psutil.cpu_count() or 1
    rows = []
    for p in procs:
        try:
            if p.pid in mine or p.pid in (0, 4):
                continue
            rows.append({"name": p.info["name"], "pid": p.pid, "cpu": round(p.cpu_percent(None) / ncpu, 1),
                         "mem_mb": int(p.memory_info().rss / 1048576)})
        except Exception:
            continue
    vm = psutil.virtual_memory()
    return {"cpu_total": total, "top_cpu": sorted(rows, key=lambda r: -r["cpu"])[:8], "top_mem": sorted(rows, key=lambda r: -r["mem_mb"])[:8],
            "ram_pct": vm.percent, "ram_avail_gb": round(vm.available / 1024 ** 3, 1), "ram_total_gb": round(vm.total / 1024 ** 3, 1)}


def latency_snapshot(seconds=2.0):
    if DEMO:
        return {"dpc_pct": 0.42, "irq_pct": 0.21, "timer_res_ms": 0.5 if TIMER.active else 15.625,
                "sleep1_mean": 1.05 if TIMER.active else 15.9, "sleep1_p99": 1.4 if TIMER.active else 16.6, "cpu_eff_mhz": 1480}
    pdh = PdhQuery({k: PERF_PATHS[k] for k in ("dpc", "irq", "perf", "freq", "limit", "util")})
    time.sleep(seconds)
    d = perf_digest(pdh.collect()) if pdh.ok else {}
    pdh.close()
    d["timer_res_ms"] = timer_resolution_ms()
    d["sleep1_mean"], d["sleep1_p99"] = bench_timer_jitter(200)
    return d


def gpu_topology(cim):
    names = [str(v.get("Name") or "") for v in as_list((cim or {}).get("vc")) if isinstance(v, dict)]
    discrete = [n for n in names if re.search(r"nvidia|geforce|rtx|gtx|radeon rx|radeon pro|arc a", n, re.I)]
    integrated = [n for n in names if n not in discrete and re.search(r"intel|amd|radeon|uhd|iris", n, re.I)]
    return {"names": names, "discrete": discrete, "integrated": integrated, "hybrid": bool(discrete and integrated)}


def nvidia_driver_age(cim):
    for v in as_list((cim or {}).get("vc")):
        if isinstance(v, dict) and re.search(r"nvidia|geforce|rtx|gtx", str(v.get("Name") or ""), re.I) and v.get("DriverDate"):
            try:
                d = datetime.strptime(str(v["DriverDate"])[:10], "%Y-%m-%d")
                return str(v["DriverDate"])[:10], (datetime.now() - d).days
            except ValueError:
                return str(v["DriverDate"]), None
    return None, None


def network_snapshot(cim):
    if not (LIVE_WIN or DEMO):
        return {"skipped": True}
    gw = None
    for g in as_list((cim or {}).get("gw")):
        if isinstance(g, dict) and g.get("NextHop") and g["NextHop"] not in ("0.0.0.0", "::"):
            gw = g["NextHop"]
            break
    adapters = [a for a in as_list((cim or {}).get("na")) if isinstance(a, dict)]
    is_wifi = any("802.11" in str(a.get("Medium") or "") or "wi-fi" in str(a.get("Name") or "").lower()
                  or "wireless" in str(a.get("InterfaceDescription") or "").lower() for a in adapters)
    res = {}
    targets = {"gateway": gw, "cloudflare": "1.1.1.1", "google": "8.8.8.8"}
    ths = []
    for k, ip in targets.items():
        if ip:
            th = threading.Thread(target=lambda k=k, ip=ip: res.__setitem__(k, ping_stats(ping(ip, 25, 0.1, 1000))), daemon=True)
            th.start()
            ths.append(th)
    for th in ths:
        th.join(20)
    return {"gateway_ip": gw, "is_wifi": is_wifi, "wifi": wifi_info() if is_wifi else None,
            "adapters": [{"name": a.get("Name"), "desc": a.get("InterfaceDescription"), "speed": a.get("LinkSpeed"), "medium": a.get("Medium")}
                         for a in adapters], "ping": res}


def storage_snapshot(cim):
    cim = cim or {}
    drives = drives_info()
    pd = {str(d.get("DeviceId")): d for d in as_list(cim.get("pd")) if isinstance(d, dict)}
    rc = {str(r.get("DeviceId")): r for r in as_list(cim.get("rc")) if isinstance(r, dict)}
    part = {str(p.get("Letter") or "").upper(): str(p.get("DiskNumber")) for p in as_list(cim.get("part")) if isinstance(p, dict)}
    for d in drives:
        dn = part.get(str(d.get("letter", "")).upper())
        if dn in pd:
            d.update({"media": pd[dn].get("MediaType"), "bus": pd[dn].get("BusType"), "health": pd[dn].get("Health"),
                      "model": pd[dn].get("FriendlyName")})
        if dn in rc:
            r = rc[dn]
            d.update({"wear": r.get("Wear"), "temp": r.get("Temperature"), "read_err": r.get("ReadErrorsTotal"),
                      "write_err": r.get("WriteErrorsTotal"), "hours": r.get("PowerOnHours")})
    sysd = (os.environ.get("SystemDrive") or "C:")[:1].upper() if (IS_WIN or DEMO) else "/"
    return {"drives": drives, "system": sysd, "trim": trim_enabled() if (LIVE_WIN or DRY_RUN) else None,
            "hibernate": hibernate_enabled() if (IS_WIN or DEMO) else None, "hiberfil": hiberfil_bytes(),
            "pagefile": [p for p in as_list(cim.get("pf")) if isinstance(p, dict)],
            "auto_pagefile": (cim.get("cs") or {}).get("AutomaticManagedPagefile") if isinstance(cim.get("cs"), dict) else None}


def full_scan(opts=None, progress=None, stop=None, hw=None):
    """Measures everything VOLT can see. opts: net, junk, bench, stress (bools). progress(step_key)."""
    opts = dict({"net": True, "junk": True, "bench": False, "stress": False}, **(opts or {}))
    progress = progress or (lambda k: None)
    stop = stop or (lambda: False)
    t0 = time.time()
    scan = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "version": APP_VERSION, "demo": DEMO, "dry": DRY_RUN, "opts": opts}
    progress("hw")
    hw = hw if (hw and hw.get("scanned_at")) else (demo_hardware() if DEMO else detect_hardware())
    scan["hw"] = hw
    cim = scan_cim()
    scan["gpu"] = gpu_topology(cim)
    scan["apps"] = [a for a in as_list(cim.get("apps")) if isinstance(a, dict)]
    scan["system"] = {"model": ("%s %s" % ((cim.get("cs") or {}).get("Manufacturer", ""), (cim.get("cs") or {}).get("Model", ""))).strip()
                      if isinstance(cim.get("cs"), dict) else "", "uptime_days": uptime_days(), "reboot": reboot_pending(),
                      "win11": is_win11(hw)}
    scan["driver_date"], scan["driver_age"] = nvidia_driver_age(cim)
    progress("power")
    scan["power"] = {"plan": list(powercfg_active()), "overlay": power_overlay_get(), "source": power_source()}
    scan["displays"] = display_info()
    scan["tweaks"] = tweak_states()
    progress("security")
    dg = cim.get("dg") if isinstance(cim.get("dg"), dict) else {}
    running = as_list(dg.get("SecurityServicesRunning"))
    scan["security"] = {"vbs": dg.get("VirtualizationBasedSecurityStatus"), "hvci": 2 in running, "cred_guard": 1 in running}
    if stop():
        return None
    progress("latency")
    scan["latency"] = latency_snapshot()
    progress("background")
    scan["background"] = background_snapshot()
    svc = {}
    for n in list(SAFE_SERVICES) + list(OPTIONAL_SERVICES):
        i = service_info(n)
        if i:
            svc[n] = i
    scan["services"] = svc
    progress("startup")
    scan["startup"] = [dict(e, verdict=startup_verdict(e)) for e in startup_entries()]
    scan["programs"] = [p for p in installed_programs() if p.get("verdict") in ("off", "maybe") or re.search(AV_PATTERN, p["name"], re.I)]
    scan["appx"] = [a for a in appx_packages() if a.get("verdict") == "off"]
    if stop():
        return None
    progress("storage")
    scan["storage"] = storage_snapshot(cim)
    progress("games")
    games = find_games()
    media = {d.get("letter"): d.get("media") for d in scan["storage"]["drives"]}
    for g in games:
        g["gpu_pref"] = gpu_pref_get(g["exe"])
        g["drive"] = g["exe"][:1].upper() if re.match(r"^[A-Za-z]:", g["exe"]) else ""
        g["media"] = media.get(g["drive"])
    scan["games"] = games
    if opts.get("net") and not stop():
        progress("network")
        scan["network"] = network_snapshot(cim)
    if opts.get("junk") and not stop():
        progress("junk")
        scan["junk"] = clean_analyze(CLEAN_DEFAULT, stop=stop)
    if opts.get("bench") and not stop():
        progress("bench")
        s = run_synthetic(lambda k: None)
        RUNS.add(make_run("synthetic", "full scan", hw, scan["tweaks"], synth=s))
        scan["bench"] = s
    if opts.get("stress") and not stop():
        progress("stress")
        run_stress("combo" if (NVSMI or DEMO) else "cpu", 60, stop=stop)
    st = latest_stress()
    if st:
        scan["stress_ref"] = {"when": st.get("when"), "kind": st.get("kind"), "seconds": st.get("duration") or st.get("seconds"),
                              "summary": st.get("summary"), "verdicts": st.get("verdicts"), "gpu_info": st.get("gpu_info")}
    scan["autotune"] = read_json(SETTINGS_FILE, {}).get("autotune")
    took = round(time.time() - t0, 1)
    if DEMO:   # demo probes answer instantly; show what a real run of these options takes
        took = max(took, 28.4 + 3.0 * bool(opts.get("net")) + 25.0 * bool(opts.get("bench")) + 60.0 * bool(opts.get("stress")))
    scan["took_s"] = took
    scan["fixes"] = build_fixes(scan)
    scan["score"] = score_scan(scan)
    save_scan(scan)
    return scan


def _fx(key, cat, sev, args=(), action=None, safe=False, reboot=False, risk="none", targs=(), items=None):
    return {"key": key, "cat": cat, "sev": sev, "args": list(args), "targs": list(targs), "action": action or {"type": "none"},
            "safe": bool(safe), "reboot": bool(reboot), "risk": risk, "items": items or []}


def _names(items, n=5):
    items = [str(x) for x in items if x]
    return ", ".join(items[:n]) + (" +%d" % (len(items) - n) if len(items) > n else "")


def stress_fixes(st, laptop):
    """Fixes that follow from a stress test record (also used by the STRESS page)."""
    out = []
    if not st:
        out.append(_fx("no_stress", "thermal", "low", (), {"type": "goto", "page": "stress"}))
        return out
    v, s = st.get("verdicts") or {}, st.get("summary") or {}
    if v.get("stability") == "fail":
        out.append(_fx("unstable", "thermal", "high", (s.get("cpu_errors", 0), s.get("ram_errors", 0), s.get("gpu_errors", 0))))
    if v.get("cpu") in ("heavy", "mild"):
        early = s.get("cpu_eff_p_mhz_early") or s.get("cpu_eff_mhz_early") or 0
        late = s.get("cpu_eff_p_mhz_late") or s.get("cpu_eff_mhz_late") or 0
        drop = s.get("cpu_eff_p_mhz_drop", s.get("cpu_eff_mhz_drop", s.get("gflops_drop"))) or 0
        out.append(_fx("cpu_throttle_l" if laptop else "cpu_throttle", "thermal", "high" if v["cpu"] == "heavy" else "med",
                       (drop, int(early), int(late))))
    if v.get("cpu_hot") and s.get("tz_max_c_max"):
        out.append(_fx("tz_hot", "thermal", "med", (s["tz_max_c_max"],)))
    if v.get("gpu") == "igpu":
        out.append(_fx("gpu_igpu", "thermal", "high", ((st.get("gpu_info") or {}).get("renderer") or "?",)))
    elif v.get("gpu") == "thermal":
        out.append(_fx("gpu_thermal", "thermal", "med", (max(s.get("gpu_thermal_pct") or 0, s.get("gpu_hw_slow_pct") or 0), s.get("gpu_temp_max") or 0)))
    if laptop and st.get("kind") in ("combo", "full") and v.get("cpu") in ("heavy", "mild"):
        out.append(_fx("fps_cap", "thermal", "med", ()))
    return out


def build_fixes(scan):
    hw = scan.get("hw") or {}
    laptop = bool(hw.get("laptop"))
    tw = scan.get("tweaks") or {}
    out = []
    # ---- setup -------------------------------------------------------------------------------------
    for d in scan.get("displays") or []:
        if d.get("max_hz") and d.get("hz") and d["max_hz"] - d["hz"] >= 10:
            out.append(_fx("refresh", "setup", "high", (d.get("name") or d["device"], d["hz"], d["max_hz"]),
                           {"type": "fixes", "fixes": [{"kind": "hz", "target": d["device"], "kw": {"hz": d["max_hz"]}}]}, safe=True))
    src = (scan.get("power") or {}).get("source") or {}
    if laptop and src.get("on_ac") is False:
        out.append(_fx("battery", "setup", "high", (src.get("battery") or 0,)))
    if laptop:
        if (scan.get("power") or {}).get("overlay") not in (None, "performance") and not tw.get("power_plan"):
            out.append(_fx("power_mode", "setup", "high", (), {"type": "tweaks", "ids": ["power_mode"]}, safe=True))
        oem = next((a for a in scan.get("apps") or [] if re.search(r"omen|command center|victus|vantage|legion|armoury|msi center|"
                                                                   r"dragon center|alienware|nitrosense|predatorsense|gaming hub",
                                                                   str(a.get("Name")), re.I)), None)
        if oem:
            out.append(_fx("oem", "setup", "med", (oem["Name"],), {"type": "app", "appid": oem["AppID"], "name": oem["Name"]}))
        else:
            out.append(_fx("oem_na", "setup", "med"))
    elif not tw.get("power_plan"):
        out.append(_fx("power_plan", "setup", "med", (((scan.get("power") or {}).get("plan") or [None, "?"])[1] or "?",),
                       {"type": "tweaks", "ids": ["power_plan"]}, safe=True))
    lat = scan.get("latency") or {}
    missing_timer = [t for t in ("timer_res", "timer_global") if not tw.get(t) and (t != "timer_global" or (scan.get("system") or {}).get("win11"))]
    if missing_timer:
        out.append(_fx("timer", "setup", "med", (lat.get("timer_res_ms") or 15.625, lat.get("sleep1_p99") or 0),
                       {"type": "tweaks", "ids": missing_timer}, safe=True, reboot="timer_global" in missing_timer))
    if not tw.get("game_dvr"):
        out.append(_fx("game_dvr", "setup", "med", (), {"type": "tweaks", "ids": ["game_dvr"]}, safe=True))
    rest = [t for t in (("mouse_accel",) if laptop else ("usb_suspend", "pcie_aspm", "mouse_accel")) if not tw.get(t)]
    if rest:
        out.append(_fx("safe_rest", "setup", "low", (_names([TWEAK_BY_ID[t].name() for t in rest]),), {"type": "tweaks", "ids": rest}, safe=True))
    if (scan.get("system") or {}).get("win11") and not tw.get("windowed_opt"):
        out.append(_fx("windowed", "setup", "low", (), {"type": "tweaks", "ids": ["windowed_opt"]}, safe=True))
    gtop = scan.get("gpu") or {}
    todo = [g for g in scan.get("games") or [] if g.get("gpu_pref") != 2]
    if gtop.get("hybrid") and todo:
        out.append(_fx("gpu_pref", "setup", "high" if laptop else "med", (len(todo), _names([g["name"] for g in todo])),
                       {"type": "fixes", "fixes": [{"kind": "gpu", "target": g["exe"], "kw": {"pref": 2, "name": g["name"]}} for g in todo]},
                       safe=True, items=[g["name"] for g in todo]))
    if re.search(r"RTX\s?(40|50)\d\d", str(hw.get("gpu") or ""), re.I) and not tw.get("hags"):
        out.append(_fx("hags", "setup", "low", (), {"type": "tweaks", "ids": ["hags"]}, reboot=True, risk="low"))
    ddate, dage = scan.get("driver_date"), scan.get("driver_age")
    if dage is not None and dage > 150:
        nv_app = next((a for a in scan.get("apps") or [] if re.search(r"nvidia app|geforce experience", str(a.get("Name")), re.I)), None)
        out.append(_fx("driver", "setup", "med" if dage > 300 else "low", (ddate, dage),
                       {"type": "app", "appid": nv_app["AppID"], "name": nv_app["Name"]} if nv_app else
                       {"type": "open", "target": "https://www.nvidia.com/en-us/geforce/drivers/"}))
    sysi = scan.get("system") or {}
    if sysi.get("reboot"):
        out.append(_fx("reboot", "setup", "med", (", ".join(sysi["reboot"]),)))
    elif sysi.get("uptime_days") and sysi["uptime_days"] >= 7:
        out.append(_fx("uptime", "setup", "low", (sysi["uptime_days"],)))
    if (scan.get("security") or {}).get("hvci"):
        out.append(_fx("hvci", "setup", "low", (), {"type": "tweaks", "ids": ["hvci_off"]}, reboot=True, risk="med"))
    if not scan.get("autotune"):
        out.append(_fx("autotune", "setup", "low", (), {"type": "autotune"}))
    # ---- thermals and stability ----------------------------------------------------------------------
    out += stress_fixes(scan.get("stress_ref"), laptop)
    # ---- background ------------------------------------------------------------------------------------
    flagged = [e for e in scan.get("startup") or [] if e.get("enabled") and e.get("verdict") == "off"]
    if flagged:
        out.append(_fx("startup", "background", "med" if len(flagged) >= 3 else "low", (len(flagged), _names([e["name"] for e in flagged])),
                       {"type": "fixes", "fixes": [{"kind": "su", "target": e["id"], "kw": {"entry": {k: e.get(k) for k in
                        ("id", "kind", "name", "command", "exe", "hive", "location", "ahive", "apath", "aname", "upath", "state")}}}
                        for e in flagged]}, safe=True, items=[e["name"] for e in flagged]))
    svc_todo = [n for n, want in SAFE_SERVICES.items() if (scan.get("services") or {}).get(n) and
                SERVICE_RANK.get(scan["services"][n].get("start"), 2) > SERVICE_RANK[want]]
    if svc_todo:
        running = any((scan["services"][n] or {}).get("status") == "running" for n in svc_todo)
        out.append(_fx("services", "background", "med" if running else "low",
                       (_names([scan["services"][n].get("display") or n for n in svc_todo]),),
                       {"type": "fixes", "fixes": [{"kind": "svc", "target": n, "kw": {"start": SAFE_SERVICES[n], "stop": True}} for n in svc_todo]},
                       safe=True, items=svc_todo))
    opt_todo = [n for n, want in OPTIONAL_SERVICES.items() if (scan.get("services") or {}).get(n) and
                SERVICE_RANK.get(scan["services"][n].get("start"), 2) > SERVICE_RANK[want]]
    if opt_todo:
        out.append(_fx("services_opt", "background", "low", (_names([scan["services"][n].get("display") or n for n in opt_todo]),),
                       {"type": "fixes", "fixes": [{"kind": "svc", "target": n, "kw": {"start": OPTIONAL_SERVICES[n], "stop": True}} for n in opt_todo]},
                       risk="low", items=opt_todo))
    bg = scan.get("background") or {}
    if (bg.get("cpu_total") or 0) >= 10:
        out.append(_fx("bg_cpu", "background", "med", (bg["cpu_total"], _names(["%s %.0f%%" % (r["name"], r["cpu"]) for r in (bg.get("top_cpu") or [])[:3]])),
                       {"type": "goto", "page": "tweaks"}))
    if (bg.get("ram_pct") or 0) >= 80:
        out.append(_fx("ram", "background", "med", (bg["ram_pct"], _names(["%s %d MB" % (r["name"], r["mem_mb"]) for r in (bg.get("top_mem") or [])[:3]]))))
    bloat = [p["name"] for p in scan.get("programs") or [] if p.get("verdict") == "off"] + [a["nice"] for a in scan.get("appx") or []]
    if bloat:
        out.append(_fx("bloat", "background", "low", (len(bloat), _names(bloat)), {"type": "goto", "page": "cleaner", "tab": 2}, items=bloat))
    avs = [p["name"] for p in scan.get("programs") or [] if re.search(AV_PATTERN, p["name"], re.I)]
    if avs:
        out.append(_fx("av", "background", "low", (_names(avs),), {"type": "goto", "page": "cleaner", "tab": 2}))
    # ---- storage ----------------------------------------------------------------------------------------
    stor = scan.get("storage") or {}
    junk = {k: v for k, v in (scan.get("junk") or {}).items()
            if k in CLEAN_BY_ID and not CLEAN_BY_ID[k].get("privacy") and CLEAN_BY_ID[k].get("special") != "recycle"}
    jt = sum(v.get("bytes", 0) for v in junk.values())
    if jt >= 500 * 1024 ** 2:
        out.append(_fx("junk", "storage", "med" if jt >= 5 * 1024 ** 3 else "low", (fmt_bytes(jt),),
                       {"type": "clean", "ids": [k for k, v in junk.items() if v.get("bytes")]}))
    sysd = next((d for d in stor.get("drives") or [] if str(d.get("letter")).upper() == str(stor.get("system")).upper()), None)
    if sysd and sysd.get("total"):
        free_pct = 100.0 * sysd["free"] / sysd["total"]
        if free_pct < 15 or sysd["free"] < 25 * 1024 ** 3:
            out.append(_fx("disk_low", "storage", "high" if free_pct < 8 else "med", (sysd["letter"], fmt_bytes(sysd["free"]), round(free_pct)),
                           {"type": "goto", "page": "cleaner", "tab": 3}))
        if stor.get("hibernate") and (stor.get("hiberfil") or 0) >= 4 * 1024 ** 3 and (not laptop or free_pct < 20):
            out.append(_fx("hiberfil", "storage", "low", (fmt_bytes(stor["hiberfil"]),), {"type": "tweaks", "ids": ["hibernate_off"]}, risk="low"))
    for d in stor.get("drives") or []:
        bad = []
        if d.get("health") and str(d["health"]).lower() not in ("healthy", "0"):
            bad.append(str(d["health"]))
        if isinstance(d.get("wear"), (int, float)) and d["wear"] >= 80:
            bad.append("wear %d%%" % d["wear"])
        if (d.get("read_err") or 0) + (d.get("write_err") or 0) > 0:
            bad.append("%d read/write errors" % ((d.get("read_err") or 0) + (d.get("write_err") or 0)))
        if bad:
            out.append(_fx("ssd", "storage", "high", ("%s %s" % (d.get("letter"), d.get("model") or ""), ", ".join(bad))))
    if stor.get("trim") is False:
        out.append(_fx("trim", "storage", "med", (), {"type": "fixes", "fixes": [{"kind": "trim", "target": "ntfs", "kw": {}}]}, safe=True))
    hdd = [g["name"] for g in scan.get("games") or [] if str(g.get("media") or "").upper() == "HDD"]
    if hdd:
        out.append(_fx("hdd_games", "storage", "med", (_names(hdd),)))
    if IS_WIN or DEMO:
        if not stor.get("pagefile") and stor.get("auto_pagefile") is False:
            out.append(_fx("pagefile", "storage", "med", ()))
    # ---- network -------------------------------------------------------------------------------------------
    net = scan.get("network") or {}
    if net and not net.get("skipped"):
        pg = (net.get("ping") or {}).get("gateway") or {}
        pi = (net.get("ping") or {}).get("cloudflare") or (net.get("ping") or {}).get("google") or {}
        wf = net.get("wifi") or {}
        if net.get("is_wifi") and ((pg.get("jitter") or 0) > 4 or (pg.get("loss") or 0) > 0.5 or (wf.get("signal") or 100) < 50
                                   or wf.get("band") == "2.4"):
            out.append(_fx("wifi", "network", "med", (wf.get("signal") or 0, wf.get("band") or "?", pg.get("avg") or 0,
                                                     pg.get("jitter") or 0, pg.get("loss") or 0)))
        if pi and ((pi.get("loss") or 0) > 1 or (pi.get("jitter") or 0) > 8) and (pg.get("loss") or 0) <= 0.5:
            out.append(_fx("isp", "network", "low", (pi.get("avg") or 0, pi.get("jitter") or 0, pi.get("loss") or 0)))
    # ---- latency --------------------------------------------------------------------------------------------
    if (lat.get("dpc_pct") or 0) + (lat.get("irq_pct") or 0) >= 2.0:
        out.append(_fx("dpc", "latency", "med", (lat.get("dpc_pct") or 0, lat.get("irq_pct") or 0),
                       {"type": "open", "target": "https://www.resplendence.com/latencymon"}))
    order = {"high": 0, "med": 1, "low": 2}
    out.sort(key=lambda r: (order[r["sev"]], FIX_CATS.index(r["cat"])))
    return out


def fix_text(rec):
    k = rec["key"]
    return (tr("fx.%s.t" % k, *rec.get("targs", [])), tr("fx.%s.y" % k, *rec.get("args", [])),
            tr("fx.%s.h" % k), tr("fx.%s.g" % k))


def fix_objects(rec):
    return [f for f in (make_fix(s) for s in (rec.get("action") or {}).get("fixes", [])) if f]


def fix_state(rec, states=None):
    """'applied' | 'partial' | 'open' | 'guided' | 'done'."""
    a = rec.get("action") or {}
    t = a.get("type")
    try:
        if t == "tweaks":
            ids = [i for i in a.get("ids", []) if i in TWEAK_BY_ID]
            st = [(states.get(i) if states is not None and i in states else TWEAK_BY_ID[i].is_applied()) for i in ids]
        elif t == "fixes":
            st = [f.is_applied() for f in fix_objects(rec)]
        elif t == "clean":
            return "done" if rec.get("done") else "open"
        elif t == "autotune":
            return "done" if read_json(SETTINGS_FILE, {}).get("autotune") else "open"
        else:
            return "guided"
    except Exception as e:
        log("fix_state %s: %r" % (rec.get("key"), e))
        return "open"
    if st and all(st):
        return "applied"
    return "partial" if any(st) else "open"


def apply_fix(rec, progress=None):
    """Applies one fix. Returns a list of error strings (empty = all good)."""
    a = rec.get("action") or {}
    errors = []
    if a.get("type") == "tweaks":
        for tid in a.get("ids", []):
            t = TWEAK_BY_ID.get(tid)
            if not t:
                continue
            try:
                if not t.is_applied():
                    if progress:
                        progress(t.name())
                    t.apply()
                    if not t.is_applied():
                        errors.append(tr("fx.not_kept", t.name()))
            except Exception as e:
                errors.append("%s: %s" % (t.name(), e))
    elif a.get("type") == "fixes":
        for f in fix_objects(rec):
            try:
                if not f.is_applied():
                    if progress:
                        progress(f.label())
                    f.apply()
                    if not f.is_applied():
                        errors.append(tr("fx.not_kept", f.label()))
            except Exception as e:
                errors.append("%s: %s" % (f.label(), e))
    return errors


def undo_fix(rec):
    a = rec.get("action") or {}
    errors = []
    if a.get("type") == "tweaks":
        for tid in a.get("ids", []):
            t = TWEAK_BY_ID.get(tid)
            if t and BACKUP.has(tid):
                try:
                    t.revert()
                except Exception as e:
                    errors.append("%s: %s" % (t.name(), e))
    elif a.get("type") == "fixes":
        for f in fix_objects(rec):
            try:
                f.revert()
            except Exception as e:
                errors.append("%s: %s" % (f.label(), e))
    return errors


def apply_all_safe(fixes, progress=None, restore_point=True):
    todo = [r for r in fixes if r.get("safe") and fix_state(r) in ("open", "partial")]
    res = {"applied": 0, "errors": [], "restore_point": None, "reboot": False}
    if not todo:
        return res
    if restore_point:
        if progress:
            progress(tr("fx.rp"))
        res["restore_point"] = create_restore_point("VOLT before fixes")
    for r in todo:
        if progress:
            progress(fix_text(r)[0])
        errs = apply_fix(r, progress)
        res["errors"] += errs
        if not errs:
            res["applied"] += 1
            res["reboot"] = res["reboot"] or r.get("reboot")
    return res


def score_scan(scan, states=None):
    sub = {c: 100.0 for c in SCORE_WEIGHTS}
    for r in scan.get("fixes") or []:
        if r["cat"] not in sub or r["key"] in NO_SCORE_KEYS:
            continue
        s = fix_state(r, states)
        if s in ("applied", "done"):
            continue
        sub[r["cat"]] -= SEV_PENALTY.get(r["sev"], 5) * (0.5 if s == "partial" else 1.0)
    unknown = set()
    if not scan.get("stress_ref"):
        unknown.add("thermal")
    if not scan.get("network") or (scan.get("network") or {}).get("skipped"):
        unknown.add("network")
    wsum = sum(w for c, w in SCORE_WEIGHTS.items() if c not in unknown)
    total = sum(max(0.0, sub[c]) * w for c, w in SCORE_WEIGHTS.items() if c not in unknown) / float(wsum or 1)
    return {"total": int(round(total)), "sub": {c: (None if c in unknown else int(round(max(0.0, sub[c])))) for c in SCORE_WEIGHTS}}


def score_verdict(total):
    return tr("sc.v4") if total >= 85 else tr("sc.v3") if total >= 65 else tr("sc.v2") if total >= 40 else tr("sc.v1")


# ---- auto-tune: A/B test of the power configuration with a real all-core load -----------------------------
def autotune_power(progress=None, stop=None, seconds=20):
    """Measures sustained all-core throughput under each power configuration, then keeps the winner if it beats
    the current setup by 3% or more. The current setup is measured before AND after the others, so heat soak
    does not bias the comparison."""
    progress = progress or (lambda m: None)
    stop = stop or (lambda: False)
    if DEMO:
        for k in ("current", "mode", "plan", "current"):
            progress(tr("at.testing", tr("at.cfg.%s" % k)))
            time.sleep(0.3)
        res = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "seconds": seconds, "winner": "mode", "gain": 6.8, "applied": True,
               "results": [{"key": "current", "gflops": 512.4, "mhz": 3980, "limit": 88.1},
                           {"key": "mode", "gflops": 547.2, "mhz": 4210, "limit": 94.6},
                           {"key": "plan", "gflops": 541.0, "mhz": 4190, "limit": 93.9}]}
        st = read_json(SETTINGS_FILE, {})
        st["autotune"] = res
        write_json(SETTINGS_FILE, st)
        TWEAK_BY_ID["power_mode"].apply()
        return res
    pm, pp = TWEAK_BY_ID["power_mode"], TWEAK_BY_ID["power_plan"]
    initial = {"power_mode": pm.is_applied(), "power_plan": pp.is_applied()}

    def set_cfg(cfg):
        """Applies a configuration; True only when Windows really holds all of it."""
        for tid, on in cfg.items():
            t = TWEAK_BY_ID[tid]
            try:
                if on and not t.is_applied():
                    t.apply()
                elif not on and BACKUP.has(tid):
                    t.revert()
            except Exception as e:
                log("autotune %s: %s" % (tid, e))
        try:
            return all(bool(TWEAK_BY_ID[tid].is_applied()) == bool(on) for tid, on in cfg.items())
        except Exception:
            return False

    def measure(key):
        progress(tr("at.testing", tr("at.cfg.%s" % key)))
        rec = run_stress("cpu", seconds, stop=stop, save=False)
        s = rec.get("summary") or {}
        return {"key": key, "gflops": s.get("gflops_avg"), "mhz": s.get("cpu_eff_p_mhz_avg") or s.get("cpu_eff_mhz_avg"),
                "limit": s.get("cpu_limit_pct_avg")}

    configs = []
    if power_overlay_get() is not None:
        configs.append(("mode", {"power_plan": False, "power_mode": True}))
    configs.append(("plan", {"power_mode": False, "power_plan": True}))
    base1 = measure("current")
    results = []
    for key, cfg in configs:
        if stop():
            break
        if not set_cfg(cfg):
            log("autotune: %s could not be set on this PC, skipped" % key)
            results.append((cfg, {"key": key, "gflops": None, "mhz": None, "limit": None, "skipped": True}))
            continue
        time.sleep(3)
        results.append((cfg, measure(key)))
    set_cfg(initial)
    time.sleep(3)
    base2 = measure("current") if not stop() else base1
    bvals = [b["gflops"] for b in (base1, base2) if b.get("gflops")]
    base = sum(bvals) / len(bvals) if bvals else None
    # the two runs of the current setup show how noisy this PC is; a winner has to beat that noise too
    spread = round(100.0 * abs(bvals[0] - bvals[1]) / base, 1) if len(bvals) == 2 and base else 0.0
    bar = max(3.0, spread)
    cur = dict(base1, gflops=round(base, 1) if base else None)
    winner, gain, applied = "current", 0.0, False
    scored = [(cfg, r) for cfg, r in results if r.get("gflops")]
    if base and scored:
        cfg, best = max(scored, key=lambda x: x[1]["gflops"])
        gain = round(100.0 * (best["gflops"] - base) / base, 1)
        if gain >= bar and not stop() and set_cfg(cfg):
            winner, applied = best["key"], True
        else:
            set_cfg(initial)
    res = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "seconds": seconds, "winner": winner, "gain": gain, "applied": applied,
           "bar": bar, "spread": spread, "untestable": bool(results) and all(r.get("skipped") for _, r in results),
           "results": [cur] + [r for _, r in results]}
    st = read_json(SETTINGS_FILE, {})
    st["autotune"] = res
    write_json(SETTINGS_FILE, st)
    log("autotune: winner %s (%+.1f%%)" % (winner, gain))
    return res


def demo_scan():
    """A finished scan for --demo and the screenshots, built by the real pipeline on demo probes."""
    return full_scan({"net": True, "junk": True, "bench": False, "stress": False}, hw=demo_hardware())


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------
def _fmt(v, nd=1):
    if v is None:
        return tr("ui.na")
    if isinstance(v, float):
        return ("%%.%df" % nd) % v
    return str(v)


def export_json(folder, hw, states):
    path = os.path.join(folder, "volt_export_%s.json" % datetime.now().strftime("%Y%m%d_%H%M%S"))
    latest = RUNS.latest_game()
    data = {"app": "%s %s" % (APP_NAME, APP_VERSION), "exported": datetime.now().isoformat(timespec="seconds"),
            "hardware": hw, "tweaks": states, "backups": BACKUP.data, "gpu": query_gpu().to_dict(),
            "runs": RUNS.runs, "recommendations": recommendations(latest, hw, states),
            "presets": load_presets(), "dry_run": DRY_RUN, "demo": DEMO}
    data.update({"scan": load_scan(), "stress": load_stress(), "clean_log": read_json(CLEAN_LOG_FILE, []),
                 "autotune": read_json(SETTINGS_FILE, {}).get("autotune"), "active_fixes": [f.id for f in active_fixes()]})
    write_json(path, data)
    return path


def export_csv(folder):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(folder, "volt_runs_%s.csv" % stamp)
    cols = ["id", "when", "type", "label", "mode", "avg_fps", "low1", "low01", "ft_avg", "ft_p99", "ft_p999",
            "ft_stdev", "stutters", "stutters_per_min", "consistency", "frames", "seconds",
            "cpu_avg", "gpu_util_avg", "gpu_temp_max", "gpu_clock_avg", "gpu_power_avg", "gpu_power_limit",
            "cpu_single", "cpu_multi", "mem_gbs", "disk_write", "disk_read", "timer_mean", "timer_p99", "total",
            "tweaks"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(cols)
        for r in RUNS.runs:
            row = {"id": r["id"], "when": r["when"], "type": r["type"], "label": r.get("label", ""),
                   "mode": r.get("mode", ""), "tweaks": "|".join(r.get("tweaks", []))}
            row.update(r.get("stats") or {})
            row.update(r.get("sensors_summary") or {})
            row.update(r.get("synth") or {})
            w.writerow([row.get(c, "") if row.get(c) is not None else "" for c in cols])
    written = [path]
    for r in RUNS.runs:
        if r.get("frametimes"):
            p = os.path.join(folder, "volt_frametimes_%s.csv" % r["id"])
            with open(p, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["frame", "frametime_ms"])
                for i, ft in enumerate(r["frametimes"]):
                    w.writerow([i, ft])
            written.append(p)
    return written


def text_summary(hw, states):
    latest = RUNS.latest_game()
    lines = ["%s %s  |  %s" % (APP_NAME, APP_VERSION, datetime.now().strftime("%Y-%m-%d %H:%M")),
             "CPU: %s  |  GPU: %s  |  RAM: %s MT/s (%s)  |  %s Hz" % (hw.get("cpu"), hw.get("gpu"), hw.get("ram_speed"),
                                                                  hw.get("ram_rated"), hw.get("refresh_hz")),
             "Mode: %s  |  Tune level: %d%%" % (mode_label(states), tune_level(states))]
    scan = load_scan()
    if scan:
        sc = score_scan(scan)
        lines.append("PC score: %d/100 (%s)  |  scan %s" % (sc["total"], score_verdict(sc["total"]), scan.get("when")))
        for r in [x for x in scan.get("fixes") or [] if fix_state(x) in ("open", "partial")][:3]:
            lines.append("- [FIX] %s" % fix_text(r)[0])
    if latest and latest.get("stats"):
        s = latest["stats"]
        lines.append("Last run [%s] %s: avg %s FPS, 1%% low %s, 0.1%% low %s, stutters/min %s, consistency %s%%" % (
            latest["type"], latest.get("label", ""), _fmt(s.get("avg_fps")), _fmt(s.get("low1")),
            _fmt(s.get("low01")), _fmt(s.get("stutters_per_min")), _fmt(s.get("consistency"), 0)))
        k, d = bottleneck(latest)
        lines.append("Bottleneck: %s" % k.upper())
    for r in recommendations(latest, hw, states)[:5]:
        lines.append("- [%s] %s: %s" % (r["sev"].upper(), r["title"], r["how"]))
    return "\n".join(lines)


def _svg_frametimes(ft, width=900, height=220):
    if not ft:
        return ""
    step = max(1, len(ft) // 1500)
    pts = ft[::step]
    mx = max(pts)
    srt = sorted(ft)
    p99 = percentile(srt, 99)
    top = max(mx, p99 * 1.2)
    xs = [i * (width - 40) / max(1, len(pts) - 1) + 30 for i in range(len(pts))]
    ys = [height - 20 - (v / top) * (height - 40) for v in pts]
    poly = " ".join("%.1f,%.1f" % (x, y) for x, y in zip(xs, ys))
    y99 = height - 20 - (p99 / top) * (height - 40)
    return ('<svg viewBox="0 0 %d %d" width="100%%" height="%d" style="background:#0f131a;border:1px solid #232c3a;border-radius:8px">'
            '<polyline fill="none" stroke="#7cff6b" stroke-width="1" points="%s"/>'
            '<line x1="30" y1="%.1f" x2="%d" y2="%.1f" stroke="#ffb454" stroke-dasharray="4 4"/>'
            '<text x="34" y="%.1f" fill="#ffb454" font-size="11">p99 %.2f ms</text>'
            '<text x="34" y="16" fill="#8b95a7" font-size="11">frametime ms, max %.2f</text></svg>'
            % (width, height, height, poly, y99, width - 10, y99, y99 - 4, p99, mx))


def export_html(folder, hw, states):
    path = os.path.join(folder, "volt_report_%s.html" % datetime.now().strftime("%Y%m%d_%H%M%S"))
    latest = RUNS.latest_game()
    recs = recommendations(latest, hw, states)
    css = ("body{background:#0b0e13;color:#d7dce6;font-family:Segoe UI,Arial,sans-serif;margin:0;padding:28px}"
           "h1{color:#7cff6b;letter-spacing:3px;font-size:22px;margin:0}h2{font-size:13px;letter-spacing:2px;color:#8b95a7;margin:26px 0 8px}"
           ".card{background:#12161e;border:1px solid #232c3a;border-radius:10px;padding:16px;margin-bottom:12px}"
           "table{border-collapse:collapse;width:100%;font-size:13px}th,td{border-bottom:1px solid #232c3a;padding:6px 8px;text-align:left}"
           "th{color:#8b95a7;font-weight:600;letter-spacing:1px;font-size:11px}.k{color:#8b95a7}.hi{color:#ff5470}.md{color:#ffb454}.lo{color:#4cc9f0}"
           ".mono{font-family:Consolas,monospace}.chip{display:inline-block;padding:2px 8px;border-radius:6px;background:#1a2230;font-size:11px;margin-right:6px}")
    h = ["<!doctype html><html><head><meta charset='utf-8'><title>VOLT report</title><style>%s</style></head><body>" % css,
         "<h1>VOLT</h1><div class='k'>%s  |  %s</div>" % (tr("app.tagline"), datetime.now().strftime("%Y-%m-%d %H:%M")),
         "<h2>%s</h2><div class='card'><table>" % tr("dash.hw")]
    for label, key, unit in (("dash.cpu", "cpu", ""), ("dash.gpu", "gpu", ""), ("dash.ram", "ram_gb", " GB"), ("dash.board", "board", ""),
                             ("dash.os", "os", ""), ("dash.display", "refresh_hz", " Hz")):
        h.append("<tr><th>%s</th><td>%s%s</td></tr>" % (tr(label), hw.get(key), unit if hw.get(key) is not None else ""))
    h.append("<tr><th>%s</th><td>%s / %s MT/s</td></tr>" % (tr("dash.xmp"), hw.get("ram_speed"), hw.get("ram_rated")))
    h.append("<tr><th>ANTI-CHEAT</th><td>%s</td></tr>" % (", ".join(hw.get("anticheat") or []) or tr("ui.none")))
    h.append("</table></div>")
    h.append("<h2>%s</h2><div class='card'>" % tr("tw.title"))
    for t in TWEAKS:
        h.append("<span class='chip'>%s: <b>%s</b></span>" % (t.name(), tr("ui.applied") if states.get(t.id) else tr("ui.not_applied")))
    h.append("</div>")
    h.append("<h2>%s</h2><div class='card'><table><tr>" % tr("bench.runs"))
    for c in ("bench.col.when", "bench.col.type", "bench.col.label", "bench.col.avg", "bench.col.low1", "bench.col.low01", "bench.col.stut", "bench.col.score"):
        h.append("<th>%s</th>" % tr(c))
    h.append("</tr>")
    for r in RUNS.runs:
        s = r.get("stats") or {}
        sc = (r.get("synth") or {}).get("total", "")
        h.append("<tr class='mono'><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            r["when"], r["type"], r.get("label", ""), _fmt(s.get("avg_fps")), _fmt(s.get("low1")), _fmt(s.get("low01")),
            _fmt(s.get("stutters_per_min")), sc))
    h.append("</table></div>")
    if latest and latest.get("frametimes"):
        h.append("<h2>%s  |  %s</h2><div class='card'>%s" % (tr("ana.chart"), latest.get("label", ""), _svg_frametimes(latest["frametimes"])))
        k, d = bottleneck(latest)
        h.append("<p><b>%s:</b> %s</p></div>" % (tr("ana.bottleneck"), d))
    import html as _html
    scan = load_scan()
    if scan:
        sc = score_scan(scan)
        h.append("<h2>%s</h2><div class='card'><b style='font-size:22px'>%d/100</b> &nbsp; <span class='k'>%s  |  %s</span><br>" % (
            tr("op.score"), sc["total"], _html.escape(score_verdict(sc["total"])), _html.escape(str(scan.get("when")))))
        for c in FIX_CATS:
            v = sc["sub"].get(c)
            h.append("<span class='chip'>%s: <b>%s</b></span>" % (tr("fx.cat.%s" % c), "n/t" if v is None else v))
        h.append("</div><h2>%s</h2>" % tr("op.fixes"))
        for r in scan.get("fixes") or []:
            t_, y_, how_, g_ = fix_text(r)
            cls = {"high": "hi", "med": "md", "low": "lo"}[r["sev"]]
            h.append("<div class='card'><b class='%s'>[%s]</b> <b>%s</b> <span class='chip'>%s</span><br><span class='k'>%s</span><br>%s</div>" % (
                cls, tr("ana.sev.%s" % r["sev"]), _html.escape(t_), fix_state(r).upper(), _html.escape(y_), _html.escape(how_)))
    stress_items = load_stress()
    if stress_items:
        h.append("<h2>%s</h2><div class='card'><table><tr>" % tr("sp.history"))
        for c in ("bench.col.when", "sp.col.test", "sp.col.time", "sp.col.stab", "sp.col.cpu", "sp.col.gpu", "sp.col.peak"):
            h.append("<th>%s</th>" % tr(c))
        h.append("<th>GFLOPS</th></tr>")
        for r in reversed(stress_items[-12:]):
            s_, v_ = r.get("summary") or {}, r.get("verdicts") or {}
            peak = max([x for x in (s_.get("tz_max_c_max") if not s_.get("tz_static") else None, s_.get("gpu_temp_max")) if x] or [0])
            h.append("<tr class='mono'><td>%s</td><td>%s</td><td>%d s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                r.get("when"), tr("sp.kind.%s" % r.get("kind", "cpu")), r.get("duration") or r.get("seconds") or 0, tr("sp.v.%s" % v_.get("stability", "pass")),
                tr("sp.v.cpu_%s" % v_["cpu"]) if v_.get("cpu") else "", tr("sp.v.gpu_%s" % v_["gpu"]) if v_.get("gpu") else "",
                ("%.0f C" % peak) if peak else "", _fmt(s_.get("gflops_avg"), 0)))
        h.append("</table></div>")
    h.append("<h2>%s</h2>" % tr("ana.recs"))
    for r in recs:
        cls = {"high": "hi", "med": "md", "low": "lo"}[r["sev"]]
        h.append("<div class='card'><b class='%s'>[%s]</b> <b>%s</b><br><span class='k'>%s</span><br>%s<br><span class='k'>%s: %s</span></div>" % (
            cls, tr("ana.sev.%s" % r["sev"]), r["title"], r["why"], r["how"], tr("ana.gain"), r["gain"]))
    h.append("</body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(h))
    return path


# ---------------------------------------------------------------------------
# UI: theme and custom widgets
# ---------------------------------------------------------------------------
C = {"bg": "#0b0e13", "panel": "#12161e", "panel2": "#171c26", "border": "#232c3a", "text": "#d7dce6",
     "muted": "#8b95a7", "dim": "#5c6675", "accent": "#7cff6b", "accent_dim": "#3f8f36", "cyan": "#4cc9f0",
     "warn": "#ffb454", "danger": "#ff5470", "track": "#2a3341"}

_FONTS = {"ui": None, "mono": None}


def font_family(kind):
    if _FONTS[kind] is None:
        try:
            fams = set(QFontDatabase.families())
        except TypeError:          # PyQt5: instance method
            fams = set(QFontDatabase().families())
        if kind == "mono":
            _FONTS[kind] = next((f for f in ("Consolas", "Cascadia Mono", "JetBrains Mono", "DejaVu Sans Mono", "Courier New") if f in fams), "monospace")
        else:
            _FONTS[kind] = next((f for f in ("Segoe UI", "Inter", "DejaVu Sans", "Arial") if f in fams), "sans-serif")
    return _FONTS[kind]


def qss():
    return """
    QWidget { background: %(bg)s; color: %(text)s; font-family: "%(ui)s"; font-size: 13px; }
    QMainWindow { background: %(bg)s; }
    QFrame#card { background: %(panel)s; border: 1px solid %(border)s; border-radius: 10px; }
    QFrame#card2 { background: %(panel2)s; border: 1px solid %(border)s; border-radius: 8px; }
    QFrame#rail { background: %(panel)s; border-right: 1px solid %(border)s; }
    QFrame#titlebar { background: %(panel)s; border-bottom: 1px solid %(border)s; }
    QFrame#statusbar { background: %(panel)s; border-top: 1px solid %(border)s; }
    QLabel { background: transparent; }
    QLabel#h1 { font-size: 18px; font-weight: 700; letter-spacing: 3px; color: %(text)s; }
    QLabel#h2 { font-size: 11px; font-weight: 700; letter-spacing: 2px; color: %(muted)s; }
    QLabel#sub { color: %(muted)s; font-size: 12px; }
    QLabel#big { font-family: "%(mono)s"; font-size: 26px; font-weight: 700; color: %(text)s; }
    QLabel#mono { font-family: "%(mono)s"; }
    QLabel#brand { font-family: "%(mono)s"; font-size: 20px; font-weight: 800; letter-spacing: 6px; color: %(accent)s; }
    QLabel#tagline { font-size: 10px; letter-spacing: 3px; color: %(muted)s; }
    QLabel#body { color: %(text)s; font-size: 12px; line-height: 1.4; }
    QPushButton { background: %(panel2)s; border: 1px solid %(border)s; border-radius: 6px; padding: 7px 14px;
                  color: %(text)s; font-weight: 600; letter-spacing: 1px; font-size: 11px; }
    QPushButton:hover { border-color: %(accent)s; color: %(accent)s; }
    QPushButton:pressed { background: %(border)s; }
    QPushButton:disabled { color: %(dim)s; border-color: %(border)s; }
    QPushButton:checked { border-color: %(accent)s; color: %(accent)s; }
    QPushButton#primary { background: %(accent)s; color: #0b0e13; border: none; }
    QPushButton#primary:hover { background: #a2ff96; color: #0b0e13; }
    QPushButton#danger { border-color: %(danger)s; color: %(danger)s; }
    QPushButton#danger:hover { background: %(danger)s; color: #0b0e13; }
    QPushButton#ghost { background: transparent; border: none; color: %(muted)s; padding: 4px 8px; }
    QPushButton#ghost:hover { color: %(accent)s; }
    QPushButton#nav { background: transparent; border: none; border-left: 3px solid transparent; border-radius: 0;
                      text-align: left; padding: 11px 18px; color: %(muted)s; font-size: 11px; letter-spacing: 2px; }
    QPushButton#nav:hover { color: %(text)s; background: %(panel2)s; }
    QPushButton#nav:checked { color: %(accent)s; border-left: 3px solid %(accent)s; background: %(panel2)s; }
    QPushButton#win { background: transparent; border: none; color: %(muted)s; font-size: 14px; padding: 2px 10px; }
    QPushButton#win:hover { color: %(text)s; }
    QPushButton#lang { background: transparent; border: 1px solid %(border)s; padding: 3px 8px; font-size: 10px; }
    QPushButton#lang:checked { border-color: %(accent)s; color: %(accent)s; }
    QScrollArea { border: none; background: transparent; }
    QScrollArea > QWidget > QWidget { background: transparent; }
    QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }
    QScrollBar::handle:vertical { background: %(track)s; border-radius: 4px; min-height: 30px; }
    QScrollBar::handle:vertical:hover { background: %(dim)s; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
    QScrollBar:horizontal { background: transparent; height: 8px; }
    QScrollBar::handle:horizontal { background: %(track)s; border-radius: 4px; }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
    QSlider::groove:horizontal { height: 4px; background: %(track)s; border-radius: 2px; }
    QSlider::handle:horizontal { background: %(accent)s; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }
    QSlider::sub-page:horizontal { background: %(accent_dim)s; border-radius: 2px; }
    QComboBox, QLineEdit, QSpinBox { background: %(panel2)s; border: 1px solid %(border)s; border-radius: 6px; padding: 6px 8px; color: %(text)s; }
    QComboBox:hover, QLineEdit:hover, QSpinBox:hover { border-color: %(dim)s; }
    QComboBox::drop-down { border: none; width: 22px; }
    QComboBox QAbstractItemView { background: %(panel2)s; border: 1px solid %(border)s; selection-background-color: %(border)s; color: %(text)s; }
    QTableWidget { background: %(panel)s; border: 1px solid %(border)s; border-radius: 8px; gridline-color: %(border)s;
                   font-family: "%(mono)s"; font-size: 12px; selection-background-color: %(border)s; }
    QHeaderView::section { background: %(panel2)s; color: %(muted)s; border: none; border-bottom: 1px solid %(border)s;
                           padding: 6px; font-size: 10px; letter-spacing: 1px; font-weight: 700; }
    QTableCornerButton::section { background: %(panel2)s; border: none; }
    QProgressBar { background: %(track)s; border: none; border-radius: 3px; height: 6px; text-align: center; color: transparent; }
    QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
    QTextEdit { background: %(panel2)s; border: 1px solid %(border)s; border-radius: 6px; font-family: "%(mono)s"; font-size: 12px; }
    QToolTip { background: %(panel2)s; color: %(text)s; border: 1px solid %(border)s; padding: 4px; }
    QMessageBox { background: %(panel)s; }
    QCheckBox { spacing: 8px; background: transparent; }
    QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid %(dim)s; border-radius: 4px; background: %(panel2)s; }
    QCheckBox::indicator:hover { border-color: %(accent)s; }
    QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; }
    QCheckBox::indicator:disabled { background: %(border)s; border-color: %(border)s; }
    QSizeGrip { background: transparent; width: 14px; height: 14px; }
    """ % dict(C, ui=font_family("ui"), mono=font_family("mono"))


class FlowLayout(QLayout):
    """Wrapping row of small widgets (the classic Qt flow layout)."""
    def __init__(self, parent=None, hspacing=6, vspacing=6):
        super().__init__(parent)
        self._items = []
        self._h, self._v = hspacing, vspacing
        self.setContentsMargins(0, 0, 0, 0)

    def add(self, w):
        self.addWidget(w)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRectF(0, 0, width, 0).toRect(), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        w = 0
        for it in self._items:
            w = max(w, it.minimumSize().width())
        return QSize(w, self.heightForWidth(max(w, 400)))

    def _do_layout(self, rect, test_only):
        x, y, line_h = rect.x(), rect.y(), 0
        for it in self._items:
            sz = it.sizeHint()
            nx = x + sz.width() + self._h
            if nx - self._h > rect.right() + 1 and line_h > 0:
                x = rect.x()
                y = y + line_h + self._v
                nx = x + sz.width() + self._h
                line_h = 0
            if not test_only:
                it.setGeometry(QRectF(x, y, sz.width(), sz.height()).toRect())
            x = nx
            line_h = max(line_h, sz.height())
        return y + line_h - rect.y()


class ToggleSwitch(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 22)
        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _get_knob(self):
        return self._pos

    def _set_knob(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get_knob, _set_knob)

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, on):          # keep the knob in sync when set programmatically
        super().setChecked(on)
        self._pos = 1.0 if on else 0.0
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        base = QColor(C["track"])
        on = QColor(C["accent"])
        mix = QColor(int(base.red() + (on.red() - base.red()) * self._pos),
                     int(base.green() + (on.green() - base.green()) * self._pos),
                     int(base.blue() + (on.blue() - base.blue()) * self._pos))
        p.setPen(Qt.NoPen)
        p.setBrush(mix if self.isEnabled() else QColor(C["border"]))
        p.drawRoundedRect(r, 11, 11)
        x = 3 + self._pos * (self.width() - 22)
        p.setBrush(QColor("#0b0e13") if self._pos > 0.5 else QColor(C["muted"]))
        p.drawEllipse(QRectF(x, 3, 16, 16))


class Card(QFrame):
    def __init__(self, title=None, parent=None, kind="card"):
        super().__init__(parent)
        self.setObjectName(kind)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(16, 14, 16, 14)
        self.v.setSpacing(8)
        self.title_lbl = None
        if title:
            self.title_lbl = QLabel(title)
            self.title_lbl.setObjectName("h2")
            self.v.addWidget(self.title_lbl)

    def add(self, w):
        self.v.addWidget(w)
        return w

    def add_text(self, text, obj="body"):
        l = QLabel(text)
        l.setObjectName(obj)
        l.setWordWrap(True)
        l.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.v.addWidget(l)
        return l


class Chip(QLabel):
    COLORS = {"muted": (C["muted"], C["panel2"]), "accent": (C["accent"], "#183a1a"), "cyan": (C["cyan"], "#12303c"),
              "warn": (C["warn"], "#3d2c12"), "danger": (C["danger"], "#3d1620"), "dim": (C["dim"], C["panel"])}

    def __init__(self, text, color="muted", parent=None):
        super().__init__(text, parent)
        self.set_color(color)
        self.setAlignment(Qt.AlignCenter)

    def set_color(self, color):
        fg, bg = self.COLORS.get(color, self.COLORS["muted"])
        self.setStyleSheet("QLabel { color: %s; background: %s; border-radius: 5px; padding: 2px 7px; font-size: 10px; "
                           "font-weight: 700; letter-spacing: 1px; }" % (fg, bg))


class Sparkline(QWidget):
    def __init__(self, maxlen=60, color=None, parent=None):
        super().__init__(parent)
        self.values = []
        self.maxlen = maxlen
        self.color = QColor(color or C["accent"])
        self.setMinimumHeight(34)
        self.vmin, self.vmax = None, None

    def push(self, v):
        if v is None:
            return
        self.values.append(float(v))
        if len(self.values) > self.maxlen:
            self.values = self.values[-self.maxlen:]
        self.update()

    def paintEvent(self, e):
        if len(self.values) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        lo = self.vmin if self.vmin is not None else min(self.values)
        hi = self.vmax if self.vmax is not None else max(self.values)
        if hi - lo < 1e-6:
            hi = lo + 1.0
        path = QPainterPath()
        n = len(self.values)
        for i, v in enumerate(self.values):
            x = i * (w - 2) / (self.maxlen - 1) + 1
            y = h - 3 - (v - lo) / (hi - lo) * (h - 6)
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        fill = QPainterPath(path)
        last_x = (n - 1) * (w - 2) / (self.maxlen - 1) + 1
        fill.lineTo(last_x, h)
        fill.lineTo(1, h)
        fill.closeSubpath()
        g = QLinearGradient(0, 0, 0, h)
        c1 = QColor(self.color)
        c1.setAlpha(70)
        c2 = QColor(self.color)
        c2.setAlpha(0)
        g.setColorAt(0, c1)
        g.setColorAt(1, c2)
        p.fillPath(fill, QBrush(g))
        p.setPen(QPen(self.color, 1.5))
        p.drawPath(path)


class StatTile(Card):
    def __init__(self, label, unit="", spark=True, parent=None, size=26):
        super().__init__(None, parent, kind="card2")
        self.v.setContentsMargins(12, 10, 12, 10)
        self.v.setSpacing(2)
        self.lbl = QLabel(label)
        self.lbl.setObjectName("h2")
        self.val = QLabel("--")
        self.val.setObjectName("big")
        if size != 26:
            self.val.setStyleSheet("font-size: %dpx;" % size)
        self.unit = unit
        self.v.addWidget(self.lbl)
        self.v.addWidget(self.val)
        self.spark = Sparkline() if spark else None
        if self.spark:
            self.v.addWidget(self.spark)
        self.setMinimumWidth(150)

    def set(self, value, fmt="%.0f"):
        if value is None:
            self.val.setText("--")
            return
        try:
            self.val.setText((fmt % value) + self.unit)
        except TypeError:
            self.val.setText(str(value) + self.unit)
        if self.spark:
            self.spark.push(value)

    def set_text(self, text):
        self.val.setText(text)


class RingGauge(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = 0
        self.setFixedSize(120, 120)

    def set(self, v):
        self.value = max(0, min(100, int(v)))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(10, 10, self.width() - 20, self.height() - 20)
        p.setPen(QPen(QColor(C["track"]), 9, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, 225 * 16, -270 * 16)
        col = QColor(C["accent"]) if self.value >= 70 else QColor(C["warn"]) if self.value >= 35 else QColor(C["danger"])
        p.setPen(QPen(col, 9, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, 225 * 16, int(-270 * 16 * self.value / 100.0))
        p.setPen(QColor(C["text"]))
        f = QFont(font_family("mono"), 22, QFont.Bold)
        p.setFont(f)
        p.drawText(r, Qt.AlignCenter, "%d%%" % self.value)


class FrametimeChart(QWidget):
    """Single-series frametime line with p99 guide, hover crosshair and tooltip."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ft = []
        self.p99 = None
        self.setMinimumHeight(220)
        self.setMouseTracking(True)
        self.hover_x = None

    def set_data(self, ft):
        self.ft = list(ft or [])
        step = max(1, len(self.ft) // 2500)
        self.pts = self.ft[::step]
        self.step = step
        self.p99 = percentile(sorted(self.ft), 99) if self.ft else None
        self.update()

    def mouseMoveEvent(self, e):
        self.hover_x = e.pos().x()
        self.update()

    def leaveEvent(self, e):
        self.hover_x = None
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(C["panel2"]))
        if not self.ft:
            p.setPen(QColor(C["muted"]))
            p.drawText(self.rect(), Qt.AlignCenter, tr("ana.no_runs"))
            return
        L, R, Tm, B = 44, 12, 12, 24
        top = max(max(self.pts), (self.p99 or 0) * 1.25)
        top = math.ceil(top / 5.0) * 5.0 if top > 5 else max(top, 1.0)
        pw, ph = w - L - R, h - Tm - B
        p.setPen(QPen(QColor(C["border"]), 1))
        f = QFont(font_family("mono"), 9)
        p.setFont(f)
        for i in range(5):
            y = Tm + ph * i / 4.0
            p.setPen(QPen(QColor(C["border"]), 1))
            p.drawLine(L, int(y), w - R, int(y))
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(0, y - 8, L - 6, 16), Qt.AlignRight | Qt.AlignVCenter, ("%.1f" if top < 20 else "%.0f") % (top * (1 - i / 4.0)))
        path = QPainterPath()
        n = len(self.pts)
        for i, v in enumerate(self.pts):
            x = L + pw * i / max(1, n - 1)
            y = Tm + ph - min(v, top) / top * ph
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        p.setPen(QPen(QColor(C["accent"]), 1.2))
        p.drawPath(path)
        if self.p99:
            y99 = Tm + ph - min(self.p99, top) / top * ph
            pen = QPen(QColor(C["warn"]), 1, Qt.DashLine)
            p.setPen(pen)
            p.drawLine(L, int(y99), w - R, int(y99))
            p.setPen(QColor(C["warn"]))
            p.drawText(L + 6, int(y99) - 4, "p99 %.2f ms" % self.p99)
        p.setPen(QColor(C["muted"]))
        p.drawText(QRectF(L, h - B + 4, pw, 18), Qt.AlignLeft, "0")
        p.drawText(QRectF(L, h - B + 4, pw, 18), Qt.AlignRight, "%d frames" % len(self.ft))
        if self.hover_x is not None and L <= self.hover_x <= w - R:
            i = int(round((self.hover_x - L) / pw * max(1, n - 1)))
            i = max(0, min(n - 1, i))
            v = self.pts[i]
            x = L + pw * i / max(1, n - 1)
            y = Tm + ph - min(v, top) / top * ph
            p.setPen(QPen(QColor(C["dim"]), 1, Qt.DotLine))
            p.drawLine(int(x), Tm, int(x), h - B)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent"]))
            p.drawEllipse(QPointF(x, y), 4, 4)
            txt = "#%d  %.2f ms  (%.0f fps)" % (i * self.step, v, 1000.0 / v if v else 0)
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(txt) + 12
            bx = min(x + 10, w - R - tw)
            p.setBrush(QColor(C["panel"]))
            p.setPen(QPen(QColor(C["border"]), 1))
            p.drawRoundedRect(QRectF(bx, Tm + 4, tw, 20), 4, 4)
            p.setPen(QColor(C["text"]))
            p.drawText(QRectF(bx + 6, Tm + 4, tw, 20), Qt.AlignVCenter, txt)


class Histogram(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.bins = []
        self.labels = []
        self.setMinimumHeight(140)

    def set_data(self, ft, nbins=24):
        self.bins, self.labels = [], []
        if not ft:
            self.update()
            return
        srt = sorted(ft)
        lo, hi = srt[0], percentile(srt, 99.5)
        if hi - lo < 1e-6:
            hi = lo + 1
        width = (hi - lo) / nbins
        counts = [0] * nbins
        for v in ft:
            k = int((v - lo) / width)
            counts[min(nbins - 1, max(0, k))] += 1
        self.bins = counts
        self.labels = [lo + i * width for i in range(nbins)]
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(C["panel2"]))
        if not self.bins:
            return
        w, h = self.width(), self.height()
        L, R, Tm, B = 10, 10, 10, 22
        n = len(self.bins)
        mx = max(self.bins) or 1
        bw = (w - L - R) / n
        p.setFont(QFont(font_family("mono"), 9))
        for i, c in enumerate(self.bins):
            bh = (h - Tm - B) * c / mx
            r = QRectF(L + i * bw + 1, h - B - bh, bw - 2, bh)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent"]) if c else QColor(C["track"]))
            p.drawRoundedRect(r, 2, 2)
        p.setPen(QColor(C["muted"]))
        for i in (0, n // 2, n - 1):
            p.drawText(QRectF(L + i * bw - 20, h - B + 4, bw + 40, 16), Qt.AlignCenter, "%.1f" % self.labels[i])


class TweakRow(QFrame):
    """One tweak: toggle, name, chips, expandable explanation."""
    def __init__(self, tweak, on_toggle, parent=None):
        super().__init__(parent)
        self.setObjectName("card2")
        self.tweak = tweak
        self.on_toggle = on_toggle
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 8, 12, 8)
        v.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.sw = ToggleSwitch()
        self.sw.clicked.connect(self._clicked)
        top.addWidget(self.sw)
        self.name = QLabel(tweak.name())
        self.name.setStyleSheet("font-weight: 600;")
        top.addWidget(self.name, 1)
        self.chips = []
        ev_color = {"measured": "accent", "situational": "cyan", "mixed": "warn", "placebo": "dim", "aim": "cyan"}[tweak.evidence]
        self.ev_chip = Chip(tr("ev.%s" % tweak.evidence), ev_color)
        top.addWidget(self.ev_chip)
        self.flag_chips = []
        for cond, key, col in ((tweak.reboot, "ui.reboot", "warn"), (tweak.relogin, "ui.relogin", "warn"),
                               (tweak.needs_admin, "ui.admin_req", "dim")):
            if cond:
                ch = Chip(tr(key), col)
                self.flag_chips.append((ch, key))
                top.addWidget(ch)
        self.state_chip = Chip(tr("ui.not_applied"), "dim")
        top.addWidget(self.state_chip)
        self.info = QPushButton("?")
        self.info.setObjectName("ghost")
        self.info.setFixedWidth(28)
        self.info.setCursor(Qt.PointingHandCursor)
        self.info.clicked.connect(self.toggle_details)
        top.addWidget(self.info)
        v.addLayout(top)
        self.details = QWidget()
        self.details.setStyleSheet("background: transparent;")
        dv = QVBoxLayout(self.details)
        dv.setContentsMargins(54, 0, 0, 4)
        dv.setSpacing(4)
        self.d_what = QLabel()
        self.d_what.setWordWrap(True)
        self.d_what.setObjectName("body")
        self.d_ev = QLabel()
        self.d_ev.setWordWrap(True)
        self.d_ev.setObjectName("sub")
        self.d_risk = QLabel()
        self.d_risk.setWordWrap(True)
        self.d_risk.setObjectName("sub")
        dv.addWidget(self.d_what)
        dv.addWidget(self.d_ev)
        dv.addWidget(self.d_risk)
        self.details.setVisible(False)
        v.addWidget(self.details)
        self.retranslate()

    def toggle_details(self):
        self.details.setVisible(not self.details.isVisible())

    def _clicked(self, on):
        self.on_toggle(self.tweak, on)

    def set_state(self, applied):
        self.sw.setChecked(bool(applied))
        self.state_chip.setText(tr("ui.applied") if applied else tr("ui.not_applied"))
        self.state_chip.set_color("accent" if applied else "dim")

    def retranslate(self):
        t = self.tweak
        self.name.setText(t.name())
        self.ev_chip.setText(tr("ev.%s" % t.evidence))
        for ch, key in self.flag_chips:
            ch.setText(tr(key))
        self.d_what.setText("%s: %s" % (tr("ui.why"), t.what()))
        self.d_ev.setText("%s: %s. %s" % (tr("ui.evidence"), tr("ev.%s" % t.evidence), tr("ev.%s.d" % t.evidence)))
        self.d_risk.setText("%s (%s): %s" % (tr("ui.risk"), tr("risk.%s" % t.risk), t.risk_text()))
        self.set_state(self.sw.isChecked())


class RecCard(Card):
    def __init__(self, rec, parent=None):
        super().__init__(None, parent, kind="card2")
        self.v.setContentsMargins(14, 10, 14, 10)
        top = QHBoxLayout()
        sev_col = {"high": "danger", "med": "warn", "low": "cyan"}[rec["sev"]]
        top.addWidget(Chip(tr("ana.sev.%s" % rec["sev"]), sev_col))
        t = QLabel(rec["title"])
        t.setStyleSheet("font-weight: 700; font-size: 13px;")
        t.setWordWrap(True)
        top.addWidget(t, 1)
        self.v.addLayout(top)
        self.add_text("%s: %s" % (tr("ana.why"), rec["why"]), "sub")
        self.add_text("%s: %s" % (tr("ana.how"), rec["how"]), "body")
        g = QLabel("%s: %s  (%s)" % (tr("ana.gain"), rec["gain"], tr("ui.est")))
        g.setObjectName("sub")
        g.setStyleSheet("color: %s; font-size: 11px;" % C["accent"])
        self.v.addWidget(g)


def h2(text):
    l = QLabel(text)
    l.setObjectName("h2")
    return l


def sub(text):
    l = QLabel(text)
    l.setObjectName("sub")
    l.setWordWrap(True)
    return l


def hline():
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setStyleSheet("color: %s; background: %s; max-height: 1px;" % (C["border"], C["border"]))
    return f


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


class Page(QScrollArea):
    """Scrollable page with a header. Subclasses fill self.body (QVBoxLayout)."""
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        self.setWidget(inner)
        self.body = QVBoxLayout(inner)
        self.body.setContentsMargins(26, 22, 26, 26)
        self.body.setSpacing(14)
        self.title = QLabel()
        self.title.setObjectName("h1")
        self.subtitle = sub("")
        self.body.addWidget(self.title)
        self.body.addWidget(self.subtitle)

    def set_header(self, title, subtitle):
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.subtitle.setVisible(bool(subtitle))

    def retranslate(self):
        pass

    def refresh(self):
        pass


class ScoreRing(QWidget):
    """0-100 score dial with a caption under the number."""
    def __init__(self, size=150, parent=None):
        super().__init__(parent)
        self.value = None
        self.caption = ""
        self.setFixedSize(size, size)

    def set(self, v, caption=""):
        self.value = None if v is None else max(0, min(100, int(v)))
        self.caption = caption
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        m = 12
        r = QRectF(m, m, w - 2 * m, h - 2 * m)
        p.setPen(QPen(QColor(C["track"]), 11, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, 225 * 16, -270 * 16)
        if self.value is not None:
            col = QColor(C["accent"]) if self.value >= 70 else QColor(C["warn"]) if self.value >= 40 else QColor(C["danger"])
            p.setPen(QPen(col, 11, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, 225 * 16, int(-270 * 16 * self.value / 100.0))
        p.setPen(QColor(C["text"]))
        p.setFont(QFont(font_family("mono"), max(12, int(h * 0.2)), QFont.Bold))
        p.drawText(QRectF(0, -h * 0.04, w, h), Qt.AlignCenter, "--" if self.value is None else str(self.value))
        if self.caption:
            f = QFont(font_family("ui"), 8, QFont.Bold)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
            p.setFont(f)
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(0, h * 0.64, w, 18), Qt.AlignHCenter | Qt.AlignTop, self.caption)


class ScoreBar(QWidget):
    """Label, bar and value on one line (sub-scores, drive usage)."""
    def __init__(self, label="", parent=None, invert=False):
        super().__init__(parent)
        self.label = label
        self.value = None
        self.text = None
        self.invert = invert
        self.setFixedHeight(22)
        self.setMinimumWidth(220)

    def set(self, v, text=None, label=None):
        self.value = v
        self.text = text
        if label is not None:
            self.label = label
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        f = QFont(font_family("ui"), 8, QFont.Bold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        p.setFont(f)
        p.setPen(QColor(C["muted"]))
        lw = min(int(w * 0.6), max(int(w * 0.34), p.fontMetrics().horizontalAdvance(self.label) + 12))
        p.drawText(QRectF(0, 0, lw, h), Qt.AlignVCenter | Qt.AlignLeft, self.label)
        bx, bw = lw + 6, w - lw - 60
        br = QRectF(bx, h / 2 - 3, bw, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["track"]))
        p.drawRoundedRect(br, 3, 3)
        if self.value is not None:
            v = max(0.0, min(100.0, float(self.value)))
            good = (100 - v) if self.invert else v
            col = QColor(C["accent"]) if good >= 70 else QColor(C["warn"]) if good >= 40 else QColor(C["danger"])
            p.setBrush(col)
            p.drawRoundedRect(QRectF(bx, h / 2 - 3, bw * v / 100.0, 6), 3, 3)
        p.setPen(QColor(C["text"]))
        p.setFont(QFont(font_family("mono"), 9, QFont.Bold))
        txt = self.text if self.text is not None else ("--" if self.value is None else "%d" % self.value)
        p.drawText(QRectF(w - 54, 0, 54, h), Qt.AlignVCenter | Qt.AlignRight, txt)


class LineChart(QWidget):
    """One point per second, several series, left and right axes with their own range, hover readout."""
    def __init__(self, series, left=(None, None), right=(None, None), unit_l="", unit_r="", parent=None):
        super().__init__(parent)
        self.series = series                       # [(key, label, color, axis 'l'|'r')]
        self.left, self.right = left, right
        self.unit_l, self.unit_r = unit_l, unit_r
        self.data = {s[0]: [] for s in series}
        self.n = 0
        self.hover_x = None
        self.setMinimumHeight(210)
        self.setMouseTracking(True)

    def clear(self):
        self.data = {s[0]: [] for s in self.series}
        self.n = 0
        self.update()

    def push(self, sample):
        for key, *_ in self.series:
            v = sample.get(key)
            self.data[key].append(float(v) if isinstance(v, (int, float)) else None)
        self.n += 1
        self.update()

    def set_samples(self, samples):
        self.clear()
        for s in samples:
            self.push(s)

    def mouseMoveEvent(self, e):
        self.hover_x = e.pos().x()
        self.update()

    def leaveEvent(self, e):
        self.hover_x = None
        self.update()

    def _range(self, axis):
        flo, fhi = self.left if axis == "l" else self.right
        vals = [v for key, _, _, ax in self.series if ax == axis for v in self.data[key] if v is not None]
        if not vals:
            return (flo if flo is not None else 0.0), (fhi if fhi is not None else 1.0)
        lo = min(vals) if flo is None else min(flo, min(vals))
        hi = max(vals) if fhi is None else max(fhi, max(vals))
        if hi - lo < 1e-6:
            hi = lo + 1.0
        pad = (hi - lo) * 0.08
        return (lo if flo is not None else lo - pad), (hi if fhi is not None else hi + pad)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(C["panel2"]))
        has_r = any(ax == "r" for *_, ax in self.series)
        L, R, Tm, B = 52, (52 if has_r else 14), 30, 22
        pw, ph = max(10, w - L - R), max(10, h - Tm - B)
        p.setFont(QFont(font_family("mono"), 8))
        lo_l, hi_l = self._range("l")
        lo_r, hi_r = self._range("r")
        for i in range(5):
            y = Tm + ph * i / 4.0
            p.setPen(QPen(QColor(C["border"]), 1))
            p.drawLine(L, int(y), w - R, int(y))
            p.setPen(QColor(C["muted"]))
            vl = hi_l - (hi_l - lo_l) * i / 4.0
            p.drawText(QRectF(0, y - 8, L - 6, 16), Qt.AlignRight | Qt.AlignVCenter, ("%.0f" if abs(hi_l) >= 20 else "%.1f") % vl)
            if has_r:
                vr = hi_r - (hi_r - lo_r) * i / 4.0
                p.drawText(QRectF(w - R + 6, y - 8, R - 6, 16), Qt.AlignLeft | Qt.AlignVCenter, ("%.0f" if abs(hi_r) >= 20 else "%.1f") % vr)
        if self.n < 2:
            p.setPen(QColor(C["dim"]))
            p.drawText(QRectF(L, Tm, pw, ph), Qt.AlignCenter, tr("sp.no_data"))
        span = max(1, self.n - 1)
        for key, label, color, axis in self.series:
            lo, hi = (lo_l, hi_l) if axis == "l" else (lo_r, hi_r)
            path = QPainterPath()
            started = False
            for i, v in enumerate(self.data[key]):
                if v is None:
                    started = False
                    continue
                x = L + pw * i / span
                y = Tm + ph - (min(max(v, lo), hi) - lo) / (hi - lo) * ph
                if not started:
                    path.moveTo(x, y)
                    started = True
                else:
                    path.lineTo(x, y)
            p.setPen(QPen(QColor(color), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        x0 = L
        p.setFont(QFont(font_family("ui"), 8, QFont.Bold))
        for key, label, color, axis in self.series:
            vals = [v for v in self.data[key] if v is not None]
            txt = "%s %s" % (label, ("%.0f" % vals[-1]) if vals else "--")
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x0, 10, 9, 9), 2, 2)
            p.setPen(QColor(C["text"]))
            tw = p.fontMetrics().horizontalAdvance(txt)
            p.drawText(QRectF(x0 + 13, 5, tw + 4, 18), Qt.AlignVCenter | Qt.AlignLeft, txt)
            x0 += tw + 30
        p.setPen(QColor(C["muted"]))
        p.setFont(QFont(font_family("mono"), 8))
        p.drawText(QRectF(L, h - B + 4, pw, 16), Qt.AlignLeft, "0 s")
        p.drawText(QRectF(L, h - B + 4, pw, 16), Qt.AlignRight, "%d s" % max(0, self.n - 1))
        if self.hover_x is not None and self.n >= 2 and L <= self.hover_x <= w - R:
            i = int(round((self.hover_x - L) / pw * span))
            i = max(0, min(self.n - 1, i))
            x = L + pw * i / span
            p.setPen(QPen(QColor(C["dim"]), 1, Qt.DotLine))
            p.drawLine(int(x), Tm, int(x), h - B)
            parts = ["%ds" % i] + ["%s %s" % (lab, ("%.1f" % self.data[k][i]) if self.data[k][i] is not None else "--")
                                   for k, lab, _, _ in self.series]
            txt = "   ".join(parts)
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(txt) + 14
            bx = min(max(L, x + 8), w - R - tw)
            p.setBrush(QColor(C["panel"]))
            p.setPen(QPen(QColor(C["border"]), 1))
            p.drawRoundedRect(QRectF(bx, Tm + 4, tw, 20), 4, 4)
            p.setPen(QColor(C["text"]))
            p.drawText(QRectF(bx + 7, Tm + 4, tw, 20), Qt.AlignVCenter, txt)


class SegmentBar(QWidget):
    """Row of exclusive tab buttons."""
    changed = Signal(int)

    def __init__(self, labels, parent=None):
        super().__init__(parent)
        h = FlowLayout(self, 6, 6)            # wraps to a second line when the labels do not fit (PT-BR is longer)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.btns = []
        for i, lab in enumerate(labels):
            b = QPushButton(lab.replace("&", "&&"))
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet("QPushButton { padding: 7px 16px; } QPushButton:checked { background: %s; color: %s; border-color: %s; }"
                            % ("#183a1a", C["accent"], C["accent"]))
            b.clicked.connect(lambda _, idx=i: self._click(idx))
            self.group.addButton(b, i)
            h.addWidget(b)
            self.btns.append(b)
        if self.btns:
            self.btns[0].setChecked(True)
        self._index = 0

    def _click(self, i):
        self._index = i
        self.changed.emit(i)

    def index(self):
        return self._index

    def set_index(self, i, emit=True):
        if 0 <= i < len(self.btns):
            self.btns[i].setChecked(True)
            self._index = i
            if emit:
                self.changed.emit(i)

    def set_labels(self, labels):
        for b, lab in zip(self.btns, labels):
            b.setText(lab.replace("&", "&&"))


class FixRow(QFrame):
    """One entry of the fix list: severity, title, evidence, state and the one-click action."""
    SEV_COL = {"high": "danger", "med": "warn", "low": "cyan"}

    def __init__(self, rec, on_action, states=None, parent=None):
        super().__init__(parent)
        self.setObjectName("card2")
        self.rec = rec
        self.on_action = on_action
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 9, 12, 9)
        v.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.sev = Chip("", self.SEV_COL.get(rec["sev"], "muted"))
        top.addWidget(self.sev)
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: 700; font-size: 13px;")
        self.title.setWordWrap(True)
        top.addWidget(self.title, 1)
        self.flags = []
        for cond, key, col in ((rec.get("safe"), "fx.safe", "accent"), (rec.get("reboot"), "ui.reboot", "warn"),
                               (rec.get("risk") == "med", "fx.tradeoff", "warn")):
            if cond:
                ch = Chip("", col)
                self.flags.append((ch, key))
                top.addWidget(ch)
        self.state = Chip("", "dim")
        top.addWidget(self.state)
        self.btn = QPushButton()
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setMinimumWidth(92)
        self.btn.clicked.connect(self._clicked)
        top.addWidget(self.btn)
        self.more = QPushButton("?")
        self.more.setObjectName("ghost")
        self.more.setFixedWidth(26)
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.clicked.connect(lambda: self.details.setVisible(not self.details.isVisible()))
        top.addWidget(self.more)
        v.addLayout(top)
        self.why = QLabel()
        self.why.setObjectName("sub")
        self.why.setWordWrap(True)
        self.why.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.why)
        self.details = QWidget()
        self.details.setStyleSheet("background: transparent;")
        dv = QVBoxLayout(self.details)
        dv.setContentsMargins(0, 2, 0, 0)
        dv.setSpacing(3)
        self.how = QLabel()
        self.how.setObjectName("body")
        self.how.setWordWrap(True)
        self.gain = QLabel()
        self.gain.setStyleSheet("color: %s; font-size: 11px;" % C["accent"])
        self.gain.setWordWrap(True)
        dv.addWidget(self.how)
        dv.addWidget(self.gain)
        self.details.setVisible(False)
        v.addWidget(self.details)
        self.busy = False
        self.mode = None
        self.retranslate(states)

    def _clicked(self):
        if not self.busy:
            self.on_action(self.rec, self.mode)

    def set_busy(self, on):
        self.busy = on
        self.btn.setEnabled(not on)
        if on:
            self.btn.setText(tr("fx.working"))

    def retranslate(self, states=None):
        t, y, h, g = fix_text(self.rec)
        self.title.setText(t)
        self.why.setText(y)
        self.how.setText("%s: %s" % (tr("ana.how"), h))
        self.gain.setText("%s: %s  (%s)" % (tr("ana.gain"), g, tr("ui.est")))
        self.sev.setText(tr("ana.sev.%s" % self.rec["sev"]))
        for ch, key in self.flags:
            ch.setText(tr(key))
        self.refresh(states)

    def refresh(self, states=None):
        st = fix_state(self.rec, states)
        a = (self.rec.get("action") or {}).get("type")
        self.mode = None
        self.btn.setObjectName("")
        if st == "applied":
            self.state.setText(tr("ui.applied"))
            self.state.set_color("accent")
            self.mode = "undo"
            self.btn.setText(tr("fx.undo"))
        elif st == "done":
            self.state.setText(tr("fx.done"))
            self.state.set_color("accent")
        elif st in ("open", "partial"):
            self.state.setText(tr("fx.partial") if st == "partial" else tr("fx.open"))
            self.state.set_color("warn" if st == "partial" else "dim")
            self.mode = "apply"
            self.btn.setObjectName("primary")
            self.btn.setText({"clean": tr("cl.clean"), "autotune": tr("fx.run")}.get(a, tr("fx.fix")))
        else:
            self.state.setText(tr("fx.guided"))
            self.state.set_color("cyan")
            if a in ("goto", "open", "app"):
                self.mode = "apply"
                self.btn.setText(tr("fx.go") if a == "goto" else tr("fx.openbtn"))
        self.btn.setVisible(self.mode is not None)
        self.btn.setEnabled(not self.busy)
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)


class CleanRow(QFrame):
    """Cleaner category: checkbox, name, what it is, size found, flags."""
    def __init__(self, cid, on_change=None, parent=None):
        super().__init__(parent)
        self.setObjectName("card2")
        self.cid = cid
        item = CLEAN_BY_ID[cid]
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(10)
        self.cb = QCheckBox()
        self.cb.setChecked(bool(item.get("default")))
        if on_change:
            self.cb.toggled.connect(lambda _: on_change())
        h.addWidget(self.cb, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.name = QLabel()
        self.name.setStyleSheet("font-weight: 600;")
        self.desc = QLabel()
        self.desc.setObjectName("sub")
        self.desc.setWordWrap(True)
        col.addWidget(self.name)
        col.addWidget(self.desc)
        h.addLayout(col, 1)
        self.chips = []
        for cond, key, colr in ((item.get("admin"), "ui.admin_req", "dim"), (item.get("rebuild"), "cl.rebuilds", "warn"),
                                (item.get("privacy"), "cl.privacy", "danger")):
            if cond:
                ch = Chip("", colr)
                self.chips.append((ch, key))
                h.addWidget(ch, 0, Qt.AlignTop)
        self.run_chip = Chip("", "warn")
        self.run_chip.setVisible(False)
        h.addWidget(self.run_chip, 0, Qt.AlignTop)
        self.size = QLabel("--")
        self.size.setObjectName("mono")
        self.size.setMinimumWidth(96)
        self.size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.size, 0, Qt.AlignTop)
        self.retranslate()

    def retranslate(self):
        self.name.setText(tr("cl.item.%s" % self.cid))
        self.desc.setText(clean_desc(self.cid))
        for ch, key in self.chips:
            ch.setText(tr(key))

    def set_result(self, r):
        if not r:
            self.size.setText("--")
            self.run_chip.setVisible(False)
            return
        self.size.setText(fmt_bytes(r.get("bytes", 0)))
        self.size.setStyleSheet("color: %s;" % (C["text"] if r.get("bytes") else C["dim"]))
        procs = r.get("running") or []
        self.run_chip.setVisible(bool(procs))
        if procs:
            self.run_chip.setText(tr("cl.running", procs[0].replace(".exe", "").upper()))


class ToggleItemRow(QFrame):
    """Toggle + title + subtitle + chips + right-hand note. Used for startup entries and services."""
    def __init__(self, on_toggle, parent=None):
        super().__init__(parent)
        self.setObjectName("card2")
        self.on_toggle = on_toggle
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 7, 12, 7)
        h.setSpacing(10)
        self.sw = ToggleSwitch()
        self.sw.clicked.connect(lambda on: self.on_toggle(self, on))
        h.addWidget(self.sw)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: 600;")
        self.subt = QLabel()
        self.subt.setObjectName("sub")
        self.subt.setWordWrap(False)
        col.addWidget(self.title)
        col.addWidget(self.subt)
        h.addLayout(col, 1)
        self.chip_box = QHBoxLayout()
        self.chip_box.setSpacing(6)
        h.addLayout(self.chip_box)
        self.note = QLabel()
        self.note.setObjectName("mono")
        self.note.setMinimumWidth(90)
        self.note.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.note)
        self.data = None

    def set(self, title, subtitle, on, chips=(), note=""):
        self.title.setText(title)
        fm = self.subt.fontMetrics()
        self.subt.setText(fm.elidedText(subtitle or "", Qt.ElideMiddle, 620))
        self.subt.setToolTip(subtitle or "")
        self.sw.setChecked(bool(on))
        clear_layout(self.chip_box)
        for text, color in chips:
            self.chip_box.addWidget(Chip(text, color))
        self.note.setText(note)


class DriveBar(QWidget):
    """Drive letter, model/media, used vs free bar."""
    def __init__(self, drive, parent=None):
        super().__init__(parent)
        self.d = drive
        self.setFixedHeight(46)
        self.setMinimumWidth(300)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        d = self.d
        w, h = self.width(), self.height()
        p.setPen(QColor(C["text"]))
        p.setFont(QFont(font_family("mono"), 11, QFont.Bold))
        p.drawText(QRectF(0, 0, 60, 24), Qt.AlignVCenter | Qt.AlignLeft, "%s:" % d.get("letter") if len(str(d.get("letter"))) == 1 else str(d.get("letter")))
        p.setFont(QFont(font_family("ui"), 9))
        p.setPen(QColor(C["muted"]))
        info = "  ".join(x for x in (d.get("model") or "", d.get("bus") or "", d.get("media") or "", d.get("fstype") or "") if x)
        p.drawText(QRectF(60, 0, w - 260, 24), Qt.AlignVCenter | Qt.AlignLeft, info)
        total = float(d.get("total") or 1)
        used_pct = 100.0 * float(d.get("used") or 0) / total
        p.setPen(QColor(C["text"]))
        p.setFont(QFont(font_family("mono"), 9))
        p.drawText(QRectF(w - 260, 0, 260, 24), Qt.AlignVCenter | Qt.AlignRight,
                   "%s %s / %s" % (fmt_bytes(d.get("free")), tr("cl.free"), fmt_bytes(d.get("total"))))
        r = QRectF(0, 28, w, 9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["track"]))
        p.drawRoundedRect(r, 4, 4)
        col = QColor(C["accent"]) if used_pct < 80 else QColor(C["warn"]) if used_pct < 90 else QColor(C["danger"])
        p.setBrush(col)
        p.drawRoundedRect(QRectF(0, 28, w * used_pct / 100.0, 9), 4, 4)


class SizeItem(QTableWidgetItem):
    """Table cell that shows formatted text but sorts by a number."""
    def __init__(self, text, key):
        super().__init__(text)
        self.key = key
        self.setData(Qt.UserRole, key)

    def __lt__(self, other):
        try:
            return float(self.key) < float(other.key)
        except (AttributeError, TypeError, ValueError):
            return str(self.text()) < str(other.text())


def table(cols, stretch=0, min_h=260):
    t = QTableWidget(0, len(cols))
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QTableWidget.SelectRows)
    t.setEditTriggers(QTableWidget.NoEditTriggers)
    t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
    t.verticalHeader().setDefaultSectionSize(28)
    t.setMinimumHeight(min_h)
    t.setHorizontalHeaderLabels(cols)
    return t


def confirm(parent, text):
    return QMessageBox.question(parent, APP_NAME, text) == QMessageBox.Yes


class StressWorker(QThread):
    tick = Signal(dict)
    note = Signal(str)
    done = Signal(dict)

    def __init__(self, kind, seconds):
        super().__init__()
        self.kind, self.seconds = kind, seconds
        self._stop = threading.Event()

    def run(self):
        try:
            rec = run_stress(self.kind, self.seconds, tick=self.tick.emit, note=self.note.emit, stop=self._stop.is_set)
        except Exception as e:
            log("stress: %r" % e)
            rec = {"error": str(e)}
        self.done.emit(rec)

    def stop(self):
        self._stop.set()


# ---------------------------------------------------------------------------
# Workers
# ---------------------------------------------------------------------------
class FnWorker(QThread):
    done = Signal(object)
    progress = Signal(str)
    failed = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs

    def run(self):
        try:
            self.done.emit(self.fn(*self.args, progress=self.progress.emit, **self.kwargs))
        except Exception as e:
            log("worker %s: %r" % (getattr(self.fn, "__name__", "?"), e))
            self.failed.emit(str(e))


class MonitorWorker(QThread):
    sample = Signal(dict)

    def __init__(self, interval=1.0):
        super().__init__()
        self.interval = interval
        self._stop = threading.Event()

    def run(self):
        while not self._stop.is_set():
            try:
                self.sample.emit(sample_sensors())
            except Exception as e:
                log("monitor: %s" % e)
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()


class CaptureWorker(QThread):
    tick = Signal(dict, int)
    done = Signal(object)

    def __init__(self, exe, process, seconds):
        super().__init__()
        self.exe, self.process, self.seconds = exe, process, seconds
        self._stop = threading.Event()

    def run(self):
        ft, samples, msg = presentmon_capture(self.exe, self.process, self.seconds,
                                             sensor_cb=lambda s, i: self.tick.emit(s, i),
                                             stop_flag=self._stop.is_set)
        self.done.emit((ft, samples, msg))

    def stop(self):
        self._stop.set()


def fmt(v, nd=1, unit=""):
    if v is None:
        return tr("ui.na")
    if isinstance(v, float):
        return (("%%.%df" % nd) % v) + unit
    return str(v) + unit


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
class DashboardPage(Page):
    def __init__(self, app):
        super().__init__(app)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.hw_card = Card(tr("dash.hw"))
        self.hw_grid = QGridLayout()
        self.hw_grid.setHorizontalSpacing(18)
        self.hw_grid.setVerticalSpacing(6)
        self.hw_card.v.addLayout(self.hw_grid)
        self.hw_card.v.addStretch()
        row.addWidget(self.hw_card, 3)

        self.status_card = Card(tr("dash.status"))
        st = QHBoxLayout()
        self.gauge = RingGauge()
        st.addWidget(self.gauge)
        col = QVBoxLayout()
        col.setSpacing(6)
        self.tune_lbl = h2(tr("dash.tune"))
        col.addWidget(self.tune_lbl)
        self.tune_sub = sub(tr("dash.tune_d"))
        col.addWidget(self.tune_sub)
        self.chips_box = QVBoxLayout()
        self.chips_box.setSpacing(4)
        col.addLayout(self.chips_box)
        col.addStretch()
        st.addLayout(col, 1)
        self.status_card.v.addLayout(st)
        row.addWidget(self.status_card, 2)
        self.body.addLayout(row)

        self.live_card = Card(tr("dash.live"))
        tiles = QGridLayout()
        tiles.setSpacing(10)
        self.t_cpu = StatTile(tr("live.cpu"), "%")
        self.t_ram = StatTile(tr("live.ram"), "%")
        self.t_gpu = StatTile(tr("live.gpu"), "%")
        self.t_gtemp = StatTile(tr("live.gtemp"), " C")
        self.t_gclk = StatTile(tr("live.gclk"), " MHz")
        self.t_gpow = StatTile(tr("live.gpow"), " W")
        for i, t in enumerate((self.t_cpu, self.t_ram, self.t_gpu, self.t_gtemp, self.t_gclk, self.t_gpow)):
            t.spark.vmin = 0
            tiles.addWidget(t, 0, i)
        self.t_cpu.spark.vmax = self.t_ram.spark.vmax = self.t_gpu.spark.vmax = 100
        self.live_card.v.addLayout(tiles)
        self.body.addWidget(self.live_card)

        self.scan_card = Card(tr("dash.scan"))
        srow = QHBoxLayout()
        srow.setSpacing(16)
        self.dash_ring = ScoreRing(112)
        srow.addWidget(self.dash_ring)
        scol = QVBoxLayout()
        scol.setSpacing(6)
        self.dash_verdict = QLabel()
        self.dash_verdict.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.dash_verdict.setWordWrap(True)
        self.dash_scan_meta = sub("")
        scol.addWidget(self.dash_verdict)
        scol.addWidget(self.dash_scan_meta)
        sbtn = QHBoxLayout()
        self.dash_btns = []
        for key, obj, fn in (("op.run", "primary", self._dash_scan), ("dash.open_fixes", "", lambda: self.app.goto_page("optimize")),
                             ("dash.stress_btn", "", lambda: self.app.goto_page("stress")),
                             ("dash.clean_btn", "", lambda: self.app.goto_page("cleaner"))):
            b = QPushButton(tr(key))
            if obj:
                b.setObjectName(obj)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            sbtn.addWidget(b)
            self.dash_btns.append((b, key))
        sbtn.addStretch()
        scol.addLayout(sbtn)
        scol.addStretch()
        srow.addLayout(scol, 1)
        self.scan_card.v.addLayout(srow)
        self.body.addWidget(self.scan_card)

        row2 = QHBoxLayout()
        row2.setSpacing(14)
        self.quick = Card(tr("dash.quick"))
        qb = QHBoxLayout()
        self.quick_btns = []
        for mid, obj in (("safe", "primary"), ("comp", ""), ("stock", "")):
            b = QPushButton(tr("pre.%s" % mid))
            if obj:
                b.setObjectName(obj)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, m=mid: self.app.apply_builtin(m))
            qb.addWidget(b)
            self.quick_btns.append((b, mid))
        qb.addStretch()
        self.quick.v.addLayout(qb)
        self.quick.v.addStretch()
        row2.addWidget(self.quick, 1)
        self.last = Card(tr("dash.last_run"))
        self.last_lbl = self.last.add_text(tr("dash.no_run"), "sub")
        self.last_kpis = QHBoxLayout()
        self.last.v.addLayout(self.last_kpis)
        self.last.v.addStretch()
        row2.addWidget(self.last, 2)
        self.body.addLayout(row2)

        self.recs_card = Card(tr("dash.recs"))
        self.recs_box = QVBoxLayout()
        self.recs_box.setSpacing(8)
        self.recs_card.v.addLayout(self.recs_box)
        self.body.addWidget(self.recs_card)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("nav.dash"), tr("app.tagline"))
        for card, key in ((self.hw_card, "dash.hw"), (self.status_card, "dash.status"), (self.live_card, "dash.live"),
                          (self.quick, "dash.quick"), (self.last, "dash.last_run"), (self.recs_card, "dash.recs")):
            card.title_lbl.setText(tr(key))
        self.tune_lbl.setText(tr("dash.tune"))
        self.tune_sub.setText(tr("dash.tune_d"))
        self.scan_card.title_lbl.setText(tr("dash.scan"))
        for b, key in self.dash_btns:
            b.setText(tr(key))
        for tile, key in ((self.t_cpu, "live.cpu"), (self.t_ram, "live.ram"), (self.t_gpu, "live.gpu"),
                          (self.t_gtemp, "live.gtemp"), (self.t_gclk, "live.gclk"), (self.t_gpow, "live.gpow")):
            tile.lbl.setText(tr(key))
        for b, mid in self.quick_btns:
            b.setText(tr("pre.%s" % mid))
        self.refresh()

    def refresh(self):
        hw, states = self.app.hw, self.app.states
        clear_layout(self.hw_grid)
        ram = "%s GB, %s MT/s (%s %s)" % (hw.get("ram_gb"), hw.get("ram_speed") or "?",
                                          tr("dash.xmp"), self.app.xmp_text())
        rows = [("dash.cpu", hw.get("cpu")), ("dash.gpu", "%s  |  %s %s" % (hw.get("gpu") or tr("ui.na"), tr("gpu.driver"), hw.get("gpu_driver") or "")),
                ("dash.ram", ram), ("dash.board", "%s  |  BIOS %s" % (hw.get("board") or tr("ui.na"), hw.get("bios") or "")),
                ("dash.os", "%s (%s)" % (hw.get("os"), hw.get("os_build"))),
                ("dash.display", "%s Hz" % (hw.get("refresh_hz") or "?")),
                ("dash.power", (powercfg_active()[1] or tr("ui.unknown")))]
        for i, (k, v) in enumerate(rows):
            kl = QLabel(tr(k))
            kl.setObjectName("h2")
            vl = QLabel(str(v))
            vl.setObjectName("mono")
            vl.setWordWrap(True)
            vl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.hw_grid.addWidget(kl, i, 0)
            self.hw_grid.addWidget(vl, i, 1)
        self.hw_grid.setColumnStretch(1, 1)
        if not hw.get("scanned_at"):
            self.hw_grid.addWidget(sub(tr("dash.scanning")), len(rows), 0, 1, 2)

        self.gauge.set(tune_level(states))
        clear_layout(self.chips_box)
        for text, col in self.app.status_chips():
            self.chips_box.addWidget(Chip(text, col), 0, Qt.AlignLeft)

        run = RUNS.latest_game()
        clear_layout(self.last_kpis)
        if run and run.get("stats"):
            s = run["stats"]
            self.last_lbl.setText("%s  |  %s  |  %s" % (run["when"], tr("bench.type.%s" % run["type"]), run.get("label") or ""))
            for key, val in (("ana.kpi.avg", fmt(s.get("avg_fps"))), ("ana.kpi.low1", fmt(s.get("low1"))),
                             ("ana.kpi.low01", fmt(s.get("low01"))), ("ana.kpi.stut", fmt(s.get("stutters_per_min")))):
                t = StatTile(tr(key), spark=False)
                t.set_text(val)
                self.last_kpis.addWidget(t)
        else:
            self.last_lbl.setText(tr("dash.no_run"))

        self.refresh_scan_card()
        clear_layout(self.recs_box)
        opt = self.app.page_by_name("optimize") if hasattr(self.app, "page_by_name") else None
        scan = opt.scan if opt is not None else None
        pending = [r for r in (scan or {}).get("fixes") or [] if fix_state(r, states) in ("open", "partial")]
        if pending:
            for r in pending[:4]:
                self.recs_box.addWidget(FixRow(r, opt.on_fix, states))
            return
        recs = recommendations(run, hw, states)
        if not recs:
            self.recs_box.addWidget(sub(tr("dash.recs_none")))
        for r in recs[:4]:
            self.recs_box.addWidget(RecCard(r))

    def refresh_scan_card(self):
        opt = self.app.page_by_name("optimize") if hasattr(self.app, "page_by_name") else None
        scan = opt.scan if opt is not None else load_scan()
        if not scan:
            self.dash_ring.set(None, tr("op.score_cap"))
            self.dash_verdict.setText(tr("dash.scan_never"))
            self.dash_scan_meta.setText(tr("dash.scan_never_d"))
            return
        sc = score_scan(scan, self.app.states)
        self.dash_ring.set(sc["total"], tr("op.score_cap"))
        self.dash_verdict.setText(score_verdict(sc["total"]))
        n_open = sum(1 for r in scan.get("fixes") or [] if fix_state(r, self.app.states) in ("open", "partial"))
        self.dash_scan_meta.setText(tr("dash.scan_meta", scan.get("when") or "?", n_open))

    def _dash_scan(self):
        self.app.goto_page("optimize")
        p = self.app.page_by_name("optimize")
        if p is not None:
            p.run_scan()

    def on_sample(self, s):
        self.t_cpu.set(s.get("cpu"))
        self.t_ram.set(s.get("ram"))
        self.t_gpu.set(s.get("gpu_util"))
        self.t_gtemp.set(s.get("gpu_temp"))
        self.t_gclk.set(s.get("gpu_clock"))
        self.t_gpow.set(s.get("gpu_power"))


class TweaksPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.rows = {}
        top = QHBoxLayout()
        top.addStretch()
        self.restore_btn = QPushButton(tr("tw.restore_all"))
        self.restore_btn.setObjectName("danger")
        self.restore_btn.setCursor(Qt.PointingHandCursor)
        self.restore_btn.clicked.connect(self.restore_all)
        top.addWidget(self.restore_btn)
        self.body.addLayout(top)
        self.cat_cards = {}
        for cat in CATEGORIES:
            card = Card(tr("tw.cat.%s" % cat))
            self.cat_cards[cat] = card
            for t in TWEAKS:
                if t.cat == cat:
                    row = TweakRow(t, self.app.toggle_tweak)
                    self.rows[t.id] = row
                    card.add(row)
            self.body.addWidget(card)
        self.bg_card = Card(tr("tw.bg"))
        self.bg_sub = self.bg_card.add_text(tr("tw.bg_sub"), "sub")
        self.bg_table = QTableWidget(0, 3)
        self.bg_table.verticalHeader().setVisible(False)
        self.bg_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.bg_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.bg_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.bg_table.setMinimumHeight(300)
        self.bg_card.add(self.bg_table)
        bb = QHBoxLayout()
        self.kill_btn = QPushButton(tr("tw.kill"))
        self.kill_btn.setObjectName("danger")
        self.kill_btn.clicked.connect(self.kill_selected)
        self.bg_refresh = QPushButton(tr("ui.refresh"))
        self.bg_refresh.clicked.connect(self.refresh_bg)
        bb.addWidget(self.bg_refresh)
        bb.addWidget(self.kill_btn)
        bb.addStretch()
        self.bg_card.v.addLayout(bb)
        self.body.addWidget(self.bg_card)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("tw.title"), tr("tw.sub"))
        self.restore_btn.setText(tr("tw.restore_all"))
        for cat, card in self.cat_cards.items():
            card.title_lbl.setText(tr("tw.cat.%s" % cat))
        for row in self.rows.values():
            row.retranslate()
        self.bg_card.title_lbl.setText(tr("tw.bg"))
        self.bg_sub.setText(tr("tw.bg_sub"))
        self.bg_table.setHorizontalHeaderLabels([tr("tw.col.proc"), tr("tw.col.cpu"), tr("tw.col.mem")])
        self.kill_btn.setText(tr("tw.kill"))
        self.bg_refresh.setText(tr("ui.refresh"))
        self.refresh()

    def refresh(self):
        for tid, row in self.rows.items():
            row.set_state(self.app.states.get(tid, False))

    def refresh_bg(self):
        procs = top_processes()
        self.bg_table.setRowCount(len(procs))
        for i, (name, pid, cpu, mem) in enumerate(procs):
            it = QTableWidgetItem("%s  (%d)" % (name, pid))
            it.setData(Qt.UserRole, pid)
            self.bg_table.setItem(i, 0, it)
            self.bg_table.setItem(i, 1, QTableWidgetItem("%.1f" % cpu))
            self.bg_table.setItem(i, 2, QTableWidgetItem("%.0f" % mem))

    def kill_selected(self):
        rows = {i.row() for i in self.bg_table.selectedIndexes()}
        for r in rows:
            it = self.bg_table.item(r, 0)
            if it:
                kill_process(it.data(Qt.UserRole))
        self.refresh_bg()

    def restore_all(self):
        if QMessageBox.question(self, APP_NAME, tr("tw.restore_all_q")) != QMessageBox.Yes:
            return
        self.app.apply_builtin("stock")


class GpuPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.info = Card(tr("nav.gpu"))
        self.info_lbl = self.info.add_text("", "mono")
        self.body.addWidget(self.info)

        self.pl_card = Card(tr("gpu.pl"))
        self.pl_what = self.pl_card.add_text("", "body")
        self.pl_risk = self.pl_card.add_text("", "sub")
        sl = QHBoxLayout()
        self.pl_slider = QSlider(Qt.Horizontal)
        self.pl_slider.setRange(100, 200)
        self.pl_val = QLabel("-- W")
        self.pl_val.setObjectName("big")
        self.pl_val.setMinimumWidth(110)
        self.pl_slider.valueChanged.connect(lambda v: self.pl_val.setText("%d W" % v))
        sl.addWidget(self.pl_slider, 1)
        sl.addWidget(self.pl_val)
        self.pl_card.v.addLayout(sl)
        bb = QHBoxLayout()
        self.pl_apply = QPushButton(tr("gpu.apply_pl"))
        self.pl_apply.setObjectName("primary")
        self.pl_apply.clicked.connect(self.apply_pl)
        self.pl_reset = QPushButton(tr("gpu.reset_pl"))
        self.pl_reset.clicked.connect(self.reset_pl)
        bb.addWidget(self.pl_apply)
        bb.addWidget(self.pl_reset)
        self.pl_range = QLabel("")
        self.pl_range.setObjectName("sub")
        bb.addWidget(self.pl_range)
        bb.addStretch()
        self.pl_card.v.addLayout(bb)
        self.body.addWidget(self.pl_card)

        self.lock_card = Card(tr("gpu.lock"))
        lk = QHBoxLayout()
        self.lock_sw = ToggleSwitch()
        self.lock_sw.clicked.connect(self.toggle_lock)
        lk.addWidget(self.lock_sw)
        self.lock_lbl = QLabel("")
        lk.addWidget(self.lock_lbl, 1)
        self.lock_card.v.addLayout(lk)
        self.lock_what = self.lock_card.add_text("", "body")
        self.lock_risk = self.lock_card.add_text("", "sub")
        self.body.addWidget(self.lock_card)

        self.ab_card = Card(tr("gpu.ab"))
        self.ab_what = self.ab_card.add_text("", "body")
        self.ab_status = self.ab_card.add_text("", "sub")
        ab = QHBoxLayout()
        self.ab_btns = []
        for i in range(1, 6):
            b = QPushButton(tr("gpu.profile", i))
            b.clicked.connect(lambda _, n=i: self.apply_ab(n))
            ab.addWidget(b)
            self.ab_btns.append(b)
        ab.addStretch()
        self.ab_card.v.addLayout(ab)
        self.body.addWidget(self.ab_card)

        self.howto = Card(tr("gpu.howto"))
        self.howto_t = self.howto.add_text("", "body")
        self.body.addWidget(self.howto)
        self.nvcp = Card(tr("gpu.nvcp"))
        self.nvcp_t = self.nvcp.add_text("", "body")
        self.body.addWidget(self.nvcp)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("gpu.title"), tr("gpu.sub"))
        self.pl_card.title_lbl.setText(tr("gpu.pl"))
        self.pl_what.setText(tr("gpu.pl_w"))
        self.pl_risk.setText("%s: %s" % (tr("ui.risk"), tr("gpu.pl_r")))
        self.pl_apply.setText(tr("gpu.apply_pl"))
        self.pl_reset.setText(tr("gpu.reset_pl"))
        self.lock_card.title_lbl.setText(tr("gpu.lock"))
        self.lock_what.setText(tr("gpu.lock_w"))
        self.lock_risk.setText("%s: %s" % (tr("ui.risk"), tr("gpu.lock_r")))
        self.ab_card.title_lbl.setText(tr("gpu.ab"))
        self.ab_what.setText(tr("gpu.ab_w"))
        for i, b in enumerate(self.ab_btns, 1):
            b.setText(tr("gpu.profile", i))
        self.howto.title_lbl.setText(tr("gpu.howto"))
        self.howto_t.setText(tr("gpu.howto_t"))
        self.nvcp.title_lbl.setText(tr("gpu.nvcp"))
        self.nvcp_t.setText(tr("gpu.nvcp_t"))
        self.refresh()

    def refresh(self):
        g = query_gpu()
        self.g = g
        if not g.ok:
            self.info_lbl.setText(tr("gpu.none"))
            for w in (self.pl_card, self.lock_card):
                w.setEnabled(False)
        else:
            self.pl_card.setEnabled(True)
            self.lock_card.setEnabled(True)
            self.info_lbl.setText("%s  |  %s %s\n%s: %s W  |  %s: %s W  |  %s: %s W .. %s W\n%s: %s MHz  |  max %s MHz  |  VRAM %s / %s MB" % (
                g.name, tr("gpu.driver"), g.driver, tr("gpu.pl"), fmt(g.power_limit, 0), tr("gpu.default"), fmt(g.power_default, 0),
                tr("gpu.range"), fmt(g.power_min, 0), fmt(g.power_max, 0), tr("live.gclk"), fmt(g.clock, 0), fmt(g.max_clock, 0),
                fmt(g.vram_used, 0), fmt(g.vram_total, 0)))
            if g.power_min and g.power_max:
                self.pl_slider.blockSignals(True)
                self.pl_slider.setRange(int(g.power_min), int(g.power_max))
                self.pl_slider.setValue(int(g.power_limit or g.power_default or g.power_min))
                self.pl_slider.blockSignals(False)
                self.pl_val.setText("%d W" % self.pl_slider.value())
                self.pl_range.setText("%s %d..%d W, %s %d W" % (tr("gpu.range"), g.power_min, g.power_max, tr("gpu.default"), g.power_default or 0))
            self.lock_sw.setChecked(bool(g.locked))
            self.lock_lbl.setText(tr("ui.applied") if g.locked else tr("ui.not_applied"))
            pl_locked = bool(self.app.hw.get("laptop")) or g.power_limit is None
            for w in (self.pl_slider, self.pl_apply, self.pl_reset):
                w.setEnabled(not pl_locked)
            if pl_locked:
                self.pl_range.setText(tr("gpu.laptop_pl"))
                self.pl_range.setWordWrap(True)
        exe = find_afterburner()
        self.ab_status.setText(tr("gpu.ab_found", exe) if exe else tr("gpu.ab_missing"))
        for b in self.ab_btns:
            b.setEnabled(bool(exe) or DRY_RUN)

    def apply_pl(self):
        ok, msg = gpu_set_power_limit(self.pl_slider.value())
        self.app.status(msg if not ok else tr("ui.done"), error=not ok)
        self.refresh()

    def reset_pl(self):
        if self.g.power_default:
            ok, msg = gpu_set_power_limit(self.g.power_default)
            self.app.status(msg if not ok else tr("ui.done"), error=not ok)
        self.refresh()

    def toggle_lock(self, on):
        ok, msg = gpu_lock_clocks(on, self.g.max_clock)
        self.app.status(msg if not ok else tr("ui.done"), error=not ok)
        self.refresh()

    def apply_ab(self, n):
        ok, msg = afterburner_apply_profile(n)
        if ok:
            st = read_json(SETTINGS_FILE, {})
            st["ab_profile"] = n
            write_json(SETTINGS_FILE, st)
        self.app.status(msg if not ok else tr("ui.done"), error=not ok)


class CpuPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.cards = {}
        for key in ("cpu.what", "cpu.yours", "cpu.ram", "cpu.steps", "cpu.signs"):
            c = Card(tr(key))
            c.body_lbl = c.add_text("", "body")
            self.cards[key] = c
            self.body.addWidget(c)
        bb = QHBoxLayout()
        self.xtu_btn = QPushButton(tr("cpu.open_xtu"))
        self.xtu_btn.setObjectName("primary")
        self.xtu_btn.clicked.connect(self.open_xtu)
        bb.addWidget(self.xtu_btn)
        self.xtu_lbl = sub("")
        bb.addWidget(self.xtu_lbl, 1)
        self.cards["cpu.steps"].v.addLayout(bb)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("cpu.title"), tr("cpu.sub"))
        for key, c in self.cards.items():
            c.title_lbl.setText(tr(key))
        self.xtu_btn.setText(tr("cpu.open_xtu"))
        self.refresh()

    def refresh(self):
        hw = self.app.hw
        self.cards["cpu.what"].body_lbl.setText(tr("cpu.what_t"))
        gen = hw.get("gen", "unknown")
        gen_key = {"13_14": "cpu.gen_13_14", "12": "cpu.gen_12", "ultra": "cpu.gen_ultra", "old": "cpu.gen_old", "mobile": "cpu.gen_mobile"}.get(gen, "cpu.gen_unknown")
        self.cards["cpu.yours"].body_lbl.setText("%s\n\n%s" % (hw.get("cpu") or "", tr(gen_key)))
        ram_line = tr("cpu.ram_t", hw.get("ram_speed") or "?", hw.get("ram_rated") or "?", "%s GB" % (hw.get("ram_gb") or "?"))
        xmp = self.app.xmp_state()
        if hw.get("laptop"):
            xmp_txt = tr("cpu.xmp_laptop")
        else:
            xmp_txt = tr("cpu.xmp_off") if xmp is False else tr("cpu.xmp_on")
        self.cards["cpu.ram"].body_lbl.setText("%s\n\n%s" % (ram_line, xmp_txt))
        self.cards["cpu.steps"].body_lbl.setText(tr("cpu.steps_t"))
        self.cards["cpu.signs"].body_lbl.setText(tr("cpu.signs_t"))
        exe = find_xtu()
        self.xtu_lbl.setText(exe or tr("cpu.xtu_missing"))
        self.xtu_btn.setEnabled(bool(exe))

    def open_xtu(self):
        exe = find_xtu()
        if exe:
            try:
                os.startfile(exe)
            except Exception as e:
                self.app.status(str(e), error=True)


class BenchPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.capture_worker = None
        self.synth_worker = None
        row = QHBoxLayout()
        row.setSpacing(14)
        self.synth = Card(tr("bench.synth"))
        self.synth_d = self.synth.add_text(tr("bench.synth_d"), "sub")
        sb = QHBoxLayout()
        self.synth_btn = QPushButton(tr("bench.run_synth"))
        self.synth_btn.setObjectName("primary")
        self.synth_btn.clicked.connect(self.run_synth)
        sb.addWidget(self.synth_btn)
        self.synth_status = sub("")
        sb.addWidget(self.synth_status, 1)
        self.synth.v.addLayout(sb)
        self.synth_tiles = QGridLayout()
        self.synth_tiles.setSpacing(8)
        self.st_tiles = {}
        for i, key in enumerate(("bench.cpu1", "bench.cpun", "bench.mem", "bench.disk", "bench.jitter", "bench.total")):
            t = StatTile(tr(key), spark=False, size=19)
            t.setMinimumWidth(110)
            self.st_tiles[key] = t
            self.synth_tiles.addWidget(t, i // 3, i % 3)
        self.synth.v.addLayout(self.synth_tiles)
        row.addWidget(self.synth, 1)

        self.game = Card(tr("bench.game"))
        self.game_d = self.game.add_text(tr("bench.game_d"), "sub")
        form = QGridLayout()
        form.setHorizontalSpacing(10)
        self.l_proc, self.l_sec, self.l_lab = h2(tr("bench.process")), h2(tr("bench.seconds")), h2(tr("bench.label"))
        self.proc = QLineEdit(read_json(SETTINGS_FILE, {}).get("last_process", "cs2.exe"))
        self.secs = QSpinBox()
        self.secs.setRange(10, 600)
        self.secs.setValue(60)
        self.label = QLineEdit()
        self.label.setPlaceholderText(tr("bench.label_ph"))
        form.addWidget(self.l_proc, 0, 0)
        form.addWidget(self.proc, 1, 0)
        form.addWidget(self.l_sec, 0, 1)
        form.addWidget(self.secs, 1, 1)
        form.addWidget(self.l_lab, 0, 2)
        form.addWidget(self.label, 1, 2)
        form.setColumnStretch(2, 1)
        self.game.v.addLayout(form)
        gb = QHBoxLayout()
        self.cap_btn = QPushButton(tr("bench.capture"))
        self.cap_btn.setObjectName("primary")
        self.cap_btn.clicked.connect(self.start_capture)
        self.stop_btn = QPushButton(tr("bench.stop"))
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_capture)
        gb.addWidget(self.cap_btn)
        gb.addWidget(self.stop_btn)
        gb.addStretch()
        self.game.v.addLayout(gb)
        self.cap_prog = QProgressBar()
        self.cap_prog.setRange(0, 100)
        self.cap_prog.setValue(0)
        self.cap_prog.setFixedHeight(6)
        self.game.add(self.cap_prog)
        self.cap_status = sub("")
        self.game.add(self.cap_status)
        self.pm_lbl = sub("")
        self.game.add(self.pm_lbl)
        row.addWidget(self.game, 1)
        self.body.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(14)
        self.imp = Card(tr("bench.import"))
        self.imp_d = self.imp.add_text(tr("bench.import_d"), "sub")
        self.imp_btn = QPushButton(tr("bench.import"))
        self.imp_btn.clicked.connect(self.import_csv)
        ib = QHBoxLayout()
        ib.addWidget(self.imp_btn)
        ib.addStretch()
        self.imp.v.addLayout(ib)
        self.imp.v.addStretch()
        row2.addWidget(self.imp, 1)
        self.man = Card(tr("bench.manual"))
        self.man_d = self.man.add_text(tr("bench.manual_d"), "sub")
        mf = QHBoxLayout()
        self.m_avg = QSpinBox()
        self.m_avg.setRange(1, 5000)
        self.m_avg.setValue(300)
        self.m_low = QSpinBox()
        self.m_low.setRange(1, 5000)
        self.m_low.setValue(150)
        self.m_label = QLineEdit()
        self.m_label.setPlaceholderText(tr("bench.label_ph"))
        self.l_mavg, self.l_mlow = h2(tr("bench.avg")), h2(tr("bench.low1"))
        mf.addWidget(self.l_mavg)
        mf.addWidget(self.m_avg)
        mf.addWidget(self.l_mlow)
        mf.addWidget(self.m_low)
        mf.addWidget(self.m_label, 1)
        self.m_btn = QPushButton(tr("bench.add_manual"))
        self.m_btn.clicked.connect(self.add_manual)
        mf.addWidget(self.m_btn)
        self.man.v.addLayout(mf)
        self.man.v.addStretch()
        row2.addWidget(self.man, 2)
        self.body.addLayout(row2)

        self.runs_card = Card(tr("bench.runs"))
        self.table = QTableWidget(0, 8)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 150)
        self.table.setColumnWidth(1, 90)
        for c in (3, 4, 5, 7):
            self.table.setColumnWidth(c, 100)
        self.table.setColumnWidth(6, 118)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setMinimumHeight(260)
        self.runs_card.add(self.table)
        rb = QHBoxLayout()
        self.del_btn = QPushButton(tr("ui.delete"))
        self.del_btn.setObjectName("danger")
        self.del_btn.clicked.connect(self.delete_selected)
        rb.addWidget(self.del_btn)
        rb.addStretch()
        self.runs_card.v.addLayout(rb)
        self.body.addWidget(self.runs_card)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("bench.title"), tr("bench.sub"))
        self.synth.title_lbl.setText(tr("bench.synth"))
        self.synth_d.setText(tr("bench.synth_d"))
        self.synth_btn.setText(tr("bench.run_synth"))
        for key, t in self.st_tiles.items():
            t.lbl.setText(tr(key))
        self.game.title_lbl.setText(tr("bench.game"))
        self.game_d.setText(tr("bench.game_d"))
        self.l_proc.setText(tr("bench.process"))
        self.l_sec.setText(tr("bench.seconds"))
        self.l_lab.setText(tr("bench.label"))
        self.label.setPlaceholderText(tr("bench.label_ph"))
        self.cap_btn.setText(tr("bench.capture"))
        self.stop_btn.setText(tr("bench.stop"))
        self.imp.title_lbl.setText(tr("bench.import"))
        self.imp_d.setText(tr("bench.import_d"))
        self.imp_btn.setText(tr("bench.import"))
        self.man.title_lbl.setText(tr("bench.manual"))
        self.man_d.setText(tr("bench.manual_d"))
        self.l_mavg.setText(tr("bench.avg"))
        self.l_mlow.setText(tr("bench.low1"))
        self.m_label.setPlaceholderText(tr("bench.label_ph"))
        self.m_btn.setText(tr("bench.add_manual"))
        self.runs_card.title_lbl.setText(tr("bench.runs"))
        self.table.setHorizontalHeaderLabels([tr("bench.col.when"), tr("bench.col.type"), tr("bench.col.label"), tr("bench.col.avg"),
                                              tr("bench.col.low1"), tr("bench.col.low01"), tr("bench.col.stut"), tr("bench.col.score")])
        self.del_btn.setText(tr("ui.delete"))
        pm = find_presentmon()
        self.pm_lbl.setText(tr("bench.pm_found", pm) if pm else tr("bench.pm_missing"))
        self.refresh()

    def refresh(self):
        runs = list(reversed(RUNS.runs))
        self.table.setRowCount(len(runs))
        for i, r in enumerate(runs):
            s = r.get("stats") or {}
            sc = (r.get("synth") or {}).get("total")
            vals = [r["when"], tr("bench.type.%s" % r["type"]), r.get("label", ""), fmt(s.get("avg_fps")), fmt(s.get("low1")),
                    fmt(s.get("low01")), fmt(s.get("stutters_per_min")), "" if sc is None else str(sc)]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setData(Qt.UserRole, r["id"])
                self.table.setItem(i, j, it)
        last = next((r for r in runs if r.get("synth")), None)
        if last:
            self.show_synth(last["synth"])

    def show_synth(self, s):
        self.st_tiles["bench.cpu1"].set_text("%.0f" % s["cpu_single"])
        self.st_tiles["bench.cpun"].set_text("%.0f" % s["cpu_multi"])
        self.st_tiles["bench.mem"].set_text("%.1f" % s["mem_gbs"])
        self.st_tiles["bench.disk"].set_text("%.0f / %.0f" % (s["disk_write"], s["disk_read"]))
        res = s.get("timer_res_ms")
        self.st_tiles["bench.jitter"].set_text("%.2f / %s" % (s["timer_p99"], ("%.2f" % res) if res else tr("ui.na")))
        self.st_tiles["bench.total"].set_text("%d" % s["total"])

    def run_synth(self):
        if self.synth_worker and self.synth_worker.isRunning():
            return
        self.synth_btn.setEnabled(False)
        self.synth_worker = FnWorker(lambda progress: run_synthetic(lambda k: progress(tr(k))))
        self.synth_worker.progress.connect(lambda m: self.synth_status.setText(tr("bench.running", m)))
        self.synth_worker.done.connect(self.synth_done)
        self.synth_worker.failed.connect(lambda e: (self.synth_status.setText(e), self.synth_btn.setEnabled(True)))
        self.synth_worker.start()

    def synth_done(self, s):
        self.synth_btn.setEnabled(True)
        self.synth_status.setText(tr("ui.done"))
        self.show_synth(s)
        run = make_run("synthetic", self.label.text().strip(), self.app.hw, self.app.states, synth=s)
        RUNS.add(run)
        self.app.status(tr("bench.saved", run["id"]))
        self.app.refresh_all()

    def start_capture(self):
        exe = find_presentmon()
        if not exe and not DEMO:
            self.cap_status.setText(tr("bench.pm_missing"))
            return
        proc = self.proc.text().strip() or "cs2.exe"
        st = read_json(SETTINGS_FILE, {})
        st["last_process"] = proc
        write_json(SETTINGS_FILE, st)
        self.cap_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.cap_prog.setValue(0)
        self.cap_status.setText(tr("bench.running", proc))
        self.capture_worker = CaptureWorker(exe, proc, self.secs.value())
        self.capture_worker.tick.connect(self.cap_tick)
        self.capture_worker.done.connect(self.cap_done)
        self.capture_worker.start()

    def stop_capture(self):
        if self.capture_worker:
            self.capture_worker.stop()

    def cap_tick(self, s, i):
        self.cap_prog.setValue(int(100.0 * (i + 1) / max(1, self.secs.value())))
        self.cap_status.setText("%ds  |  CPU %s%%  GPU %s%%  %s C  %s MHz  %s W" % (
            i + 1, fmt(s.get("cpu"), 0), fmt(s.get("gpu_util"), 0), fmt(s.get("gpu_temp"), 0), fmt(s.get("gpu_clock"), 0), fmt(s.get("gpu_power"), 0)))

    def cap_done(self, result):
        ft, samples, msg = result
        self.cap_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.cap_prog.setValue(100 if ft else 0)
        if not ft:
            self.cap_status.setText(msg or tr("bench.no_frames"))
            return
        run = make_run("game", self.label.text().strip(), self.app.hw, self.app.states, frametimes=ft, samples=samples)
        RUNS.add(run)
        self.cap_status.setText(tr("bench.saved", run["id"]) + ("  |  " + msg if msg else ""))
        self.app.refresh_all()

    def import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("bench.import"), "", "CSV (*.csv)")
        if not path:
            return
        ft = parse_frametime_csv(path)
        if len(ft) < 10:
            self.app.status(tr("bench.no_frames"), error=True)
            return
        run = make_run("import", self.label.text().strip() or os.path.basename(path), self.app.hw, self.app.states, frametimes=ft)
        RUNS.add(run)
        self.app.status(tr("bench.saved", run["id"]))
        self.app.refresh_all()

    def add_manual(self):
        run = make_run("manual", self.m_label.text().strip(), self.app.hw, self.app.states,
                       manual=(float(self.m_avg.value()), float(self.m_low.value())))
        RUNS.add(run)
        self.app.status(tr("bench.saved", run["id"]))
        self.app.refresh_all()

    def delete_selected(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        for r in rows:
            it = self.table.item(r, 0)
            if it:
                RUNS.delete(it.data(Qt.UserRole))
        self.app.refresh_all()


class AnalysisPage(Page):
    def __init__(self, app):
        super().__init__(app)
        sel = QHBoxLayout()
        self.l_run, self.l_vs = h2(tr("ana.run")), h2(tr("ana.vs"))
        self.run_combo = QComboBox()
        self.vs_combo = QComboBox()
        self.run_combo.setMinimumWidth(320)
        self.vs_combo.setMinimumWidth(320)
        self.run_combo.currentIndexChanged.connect(self.render)
        self.vs_combo.currentIndexChanged.connect(self.render)
        sel.addWidget(self.l_run)
        sel.addWidget(self.run_combo)
        sel.addSpacing(16)
        sel.addWidget(self.l_vs)
        sel.addWidget(self.vs_combo)
        sel.addStretch()
        self.body.addLayout(sel)
        self.kpi_row = QHBoxLayout()
        self.kpi_row.setSpacing(10)
        self.kpis = {}
        for key in ("ana.kpi.avg", "ana.kpi.low1", "ana.kpi.low01", "ana.kpi.p99", "ana.kpi.stut", "ana.kpi.cons"):
            t = StatTile(tr(key), spark=False)
            self.kpis[key] = t
            self.kpi_row.addWidget(t)
        self.body.addLayout(self.kpi_row)
        self.note = sub("")
        self.body.addWidget(self.note)
        self.chart_card = Card(tr("ana.chart"))
        self.chart = FrametimeChart()
        self.chart_card.add(self.chart)
        self.body.addWidget(self.chart_card)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.hist_card = Card(tr("ana.hist"))
        self.hist = Histogram()
        self.hist_card.add(self.hist)
        row.addWidget(self.hist_card, 1)
        self.bn_card = Card(tr("ana.bottleneck"))
        self.bn_chip = Chip("", "dim")
        self.bn_card.v.addWidget(self.bn_chip, 0, Qt.AlignLeft)
        self.bn_txt = self.bn_card.add_text("", "body")
        self.sens_lbl = self.bn_card.add_text("", "sub")
        self.bn_card.v.addStretch()
        row.addWidget(self.bn_card, 1)
        self.body.addLayout(row)
        self.delta_card = Card(tr("ana.delta"))
        self.delta = QTableWidget(0, 4)
        self.delta.verticalHeader().setVisible(False)
        self.delta.setEditTriggers(QTableWidget.NoEditTriggers)
        self.delta.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.delta.setFixedHeight(230)
        self.delta_card.add(self.delta)
        self.body.addWidget(self.delta_card)
        self.recs_card = Card(tr("ana.recs"))
        self.recs_box = QVBoxLayout()
        self.recs_box.setSpacing(8)
        self.recs_card.v.addLayout(self.recs_box)
        self.body.addWidget(self.recs_card)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("ana.title"), tr("ana.sub"))
        self.l_run.setText(tr("ana.run"))
        self.l_vs.setText(tr("ana.vs"))
        for key, t in self.kpis.items():
            t.lbl.setText(tr(key))
        self.chart_card.title_lbl.setText(tr("ana.chart"))
        self.hist_card.title_lbl.setText(tr("ana.hist"))
        self.bn_card.title_lbl.setText(tr("ana.bottleneck"))
        self.delta_card.title_lbl.setText(tr("ana.delta"))
        self.recs_card.title_lbl.setText(tr("ana.recs"))
        self.refresh()

    def refresh(self):
        cur = self.run_combo.currentData()
        vs = self.vs_combo.currentData()
        self.run_combo.blockSignals(True)
        self.vs_combo.blockSignals(True)
        self.run_combo.clear()
        self.vs_combo.clear()
        self.vs_combo.addItem(tr("ui.none"), None)
        for r in reversed(RUNS.runs):
            txt = "%s  %s  %s" % (r["when"], tr("bench.type.%s" % r["type"]), r.get("label", ""))
            self.run_combo.addItem(txt, r["id"])
            self.vs_combo.addItem(txt, r["id"])
        if not cur:
            lg = RUNS.latest_game()
            cur = lg["id"] if lg else None
        if cur:
            i = self.run_combo.findData(cur)
            self.run_combo.setCurrentIndex(max(0, i))
        if vs:
            i = self.vs_combo.findData(vs)
            self.vs_combo.setCurrentIndex(max(0, i))
        self.run_combo.blockSignals(False)
        self.vs_combo.blockSignals(False)
        self.render()

    def render(self):
        run = RUNS.get(self.run_combo.currentData())
        other = RUNS.get(self.vs_combo.currentData())
        s = (run or {}).get("stats") or {}
        self.kpis["ana.kpi.avg"].set_text(fmt(s.get("avg_fps")))
        self.kpis["ana.kpi.low1"].set_text(fmt(s.get("low1")))
        self.kpis["ana.kpi.low01"].set_text(fmt(s.get("low01")))
        self.kpis["ana.kpi.p99"].set_text(fmt(s.get("ft_p99"), 2, " ms"))
        self.kpis["ana.kpi.stut"].set_text(fmt(s.get("stutters_per_min")))
        self.kpis["ana.kpi.cons"].set_text(fmt(s.get("consistency"), 0, "%"))
        self.kpis["ana.kpi.cons"].setToolTip(tr("ana.cons_d"))
        self.chart.set_data((run or {}).get("frametimes"))
        self.hist.set_data((run or {}).get("frametimes"))
        is_synth = bool(run and run.get("type") == "synthetic")
        self.chart_card.setVisible(not is_synth)
        self.hist_card.setVisible(not is_synth)
        self.bn_card.setVisible(not is_synth)
        if is_synth:
            sy = run["synth"]
            self.note.setText(tr("ana.synth_note") + "   |   %s %.0f  %s %.0f  %s %.1f  %s %.0f/%.0f  %s %.2f  %s %d" % (
                tr("bench.cpu1"), sy["cpu_single"], tr("bench.cpun"), sy["cpu_multi"], tr("bench.mem"), sy["mem_gbs"],
                tr("bench.disk"), sy["disk_write"], sy["disk_read"], tr("bench.jitter"), sy["timer_p99"], tr("bench.total"), sy["total"]))
        else:
            self.note.setText("")
        if run:
            kind, txt = bottleneck(run)
            self.bn_chip.setText(tr({"cpu": "ana.cpu_bound", "gpu": "ana.gpu_bound", "balanced": "ana.balanced", "unknown": "ana.unknown_b"}[kind]))
            self.bn_chip.set_color({"cpu": "warn", "gpu": "cyan", "balanced": "accent", "unknown": "dim"}[kind])
            self.bn_txt.setText(txt)
            ss = run.get("sensors_summary") or {}
            if ss:
                self.sens_lbl.setText("%s: CPU %s%%  |  GPU %s%%  |  GPU max %s C  |  %s MHz  |  %s / %s W  |  VRAM %s MB" % (
                    tr("ana.sensors"), fmt(ss.get("cpu_avg"), 0), fmt(ss.get("gpu_util_avg"), 0), fmt(ss.get("gpu_temp_max"), 0),
                    fmt(ss.get("gpu_clock_avg"), 0), fmt(ss.get("gpu_power_avg"), 0), fmt(ss.get("gpu_power_limit"), 0), fmt(ss.get("vram_max"), 0)))
            else:
                self.sens_lbl.setText("")
        else:
            self.bn_chip.setText(tr("ana.no_runs"))
            self.bn_txt.setText("")
            self.sens_lbl.setText("")
        self.delta.setRowCount(0)
        self.delta.setHorizontalHeaderLabels(["", "A", "B", "%"])
        if run and other:
            rows = compare_runs(run, other)
            self.delta.setRowCount(len(rows))
            self.delta.setHorizontalHeaderLabels(["", run.get("label") or "A", other.get("label") or "B", tr("ana.delta") + " %"])
            for i, (label, va, vb, d) in enumerate(rows):
                self.delta.setItem(i, 0, QTableWidgetItem(tr(label)))
                self.delta.setItem(i, 1, QTableWidgetItem(fmt(va)))
                self.delta.setItem(i, 2, QTableWidgetItem(fmt(vb)))
                it = QTableWidgetItem("" if d is None else "%+.1f" % d)
                if d is not None:
                    good = d > 0 if label not in ("ana.kpi.p99", "ana.kpi.stut") else d < 0
                    it.setForeground(QColor(C["accent"]) if good else QColor(C["danger"]))
                self.delta.setItem(i, 3, it)
        self.delta_card.setVisible(bool(run and other))
        clear_layout(self.recs_box)
        for r in recommendations(run, self.app.hw, self.app.states):
            self.recs_box.addWidget(RecCard(r))


class PresetsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.builtin_card = Card(tr("pre.builtin"))
        self.builtin_box = QVBoxLayout()
        self.builtin_box.setSpacing(8)
        self.builtin_card.v.addLayout(self.builtin_box)
        self.body.addWidget(self.builtin_card)
        self.custom_card = Card(tr("pre.custom"))
        self.custom_box = QVBoxLayout()
        self.custom_box.setSpacing(8)
        self.custom_card.v.addLayout(self.custom_box)
        sb = QHBoxLayout()
        self.save_btn = QPushButton(tr("pre.save_current"))
        self.save_btn.setObjectName("primary")
        self.save_btn.clicked.connect(self.save_current)
        sb.addWidget(self.save_btn)
        sb.addStretch()
        self.custom_card.v.addLayout(sb)
        self.body.addWidget(self.custom_card)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("pre.title"), tr("pre.sub"))
        self.builtin_card.title_lbl.setText(tr("pre.builtin"))
        self.custom_card.title_lbl.setText(tr("pre.custom"))
        self.save_btn.setText(tr("pre.save_current"))
        self.refresh()

    def _mode_row(self, m, custom):
        row = Card(None, kind="card2")
        h = QHBoxLayout()
        left = QVBoxLayout()
        t = QLabel(mode_title(m))
        t.setStyleSheet("font-weight: 700; letter-spacing: 2px;")
        left.addWidget(t)
        left.addWidget(sub(mode_desc(m)))
        chips = FlowLayout()
        for tid in m.get("tweaks", []):
            if tid in TWEAK_BY_ID:
                chips.add(Chip(TWEAK_BY_ID[tid].name(), "accent" if self.app.states.get(tid) else "dim"))
        left.addLayout(chips)
        h.addLayout(left, 1)
        b = QPushButton(tr("ui.apply"))
        b.setObjectName("primary" if m.get("id") != "stock" else "danger")
        b.setFixedWidth(120)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _, mm=m: self.app.apply_mode_async(mm))
        h.addWidget(b)
        if custom:
            d = QPushButton(tr("ui.delete"))
            d.setFixedWidth(100)
            d.clicked.connect(lambda _, mm=m: self.delete_preset(mm))
            h.addWidget(d)
        row.v.addLayout(h)
        return row

    def refresh(self):
        clear_layout(self.builtin_box)
        for m in BUILTIN_MODES:
            self.builtin_box.addWidget(self._mode_row(m, False))
        clear_layout(self.custom_box)
        for m in load_presets():
            self.custom_box.addWidget(self._mode_row(m, True))

    def save_current(self):
        name, ok = QInputDialog.getText(self, APP_NAME, tr("pre.name_q"))
        if not ok or not name.strip():
            return
        items = load_presets()
        items.append(current_state_as_preset(name.strip()))
        save_presets(items)
        self.refresh()

    def delete_preset(self, m):
        save_presets([p for p in load_presets() if p.get("id") != m.get("id")])
        self.refresh()


class ExportPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.folder = EXPORT_DIR
        fr = QHBoxLayout()
        self.l_folder = h2(tr("exp.folder"))
        self.folder_lbl = QLabel(self.folder)
        self.folder_lbl.setObjectName("mono")
        self.choose_btn = QPushButton(tr("exp.choose"))
        self.choose_btn.clicked.connect(self.choose)
        self.open_btn = QPushButton(tr("exp.open"))
        self.open_btn.clicked.connect(self.open_folder)
        fr.addWidget(self.l_folder)
        fr.addWidget(self.folder_lbl, 1)
        fr.addWidget(self.choose_btn)
        fr.addWidget(self.open_btn)
        self.body.addLayout(fr)
        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards = {}
        for i, (key, fn) in enumerate((("exp.json", self.do_json), ("exp.csv", self.do_csv), ("exp.html", self.do_html), ("exp.summary", self.do_summary))):
            c = Card(tr(key))
            c.d = c.add_text(tr(key + "_d"), "sub")
            c.b = QPushButton(tr("exp.export") if key != "exp.summary" else tr("ui.copy"))
            c.b.setObjectName("primary")
            c.b.clicked.connect(fn)
            bl = QHBoxLayout()
            bl.addWidget(c.b)
            bl.addStretch()
            c.v.addStretch()
            c.v.addLayout(bl)
            self.cards[key] = c
            grid.addWidget(c, i // 2, i % 2)
        self.body.addLayout(grid)
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setMinimumHeight(200)
        self.body.addWidget(self.out)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("exp.title"), tr("exp.sub"))
        self.l_folder.setText(tr("exp.folder"))
        self.choose_btn.setText(tr("exp.choose"))
        self.open_btn.setText(tr("exp.open"))
        for key, c in self.cards.items():
            c.title_lbl.setText(tr(key))
            c.d.setText(tr(key + "_d"))
            c.b.setText(tr("exp.export") if key != "exp.summary" else tr("ui.copy"))

    def choose(self):
        d = QFileDialog.getExistingDirectory(self, tr("exp.choose"), self.folder)
        if d:
            self.folder = d
            self.folder_lbl.setText(d)

    def open_folder(self):
        try:
            if IS_WIN:
                os.startfile(self.folder)
            else:
                subprocess.Popen(["xdg-open", self.folder])
        except Exception as e:
            self.app.status(str(e), error=True)

    def _log(self, paths):
        for p in paths:
            self.out.append(tr("exp.written", p))

    def do_json(self):
        self._log([export_json(self.folder, self.app.hw, self.app.states)])

    def do_csv(self):
        self._log(export_csv(self.folder))

    def do_html(self):
        self._log([export_html(self.folder, self.app.hw, self.app.states)])

    def do_summary(self):
        txt = text_summary(self.app.hw, self.app.states)
        QGuiApplication.clipboard().setText(txt)
        self.out.append(txt)
        self.out.append(tr("ui.copied"))


class SettingsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.lang_card = Card(tr("set.lang"))
        lb = QHBoxLayout()
        self.en_btn = QPushButton("ENGLISH")
        self.pt_btn = QPushButton("PORTUGUÊS (BR)")
        for b, code in ((self.en_btn, "en"), (self.pt_btn, "pt")):
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, c=code: self.app.set_language(c))
            lb.addWidget(b)
        lb.addStretch()
        self.lang_card.v.addLayout(lb)
        self.body.addWidget(self.lang_card)
        self.paths_card = Card("PATHS")
        self.path_edits = {}
        for key, skey in (("set.pm", "presentmon_path"), ("set.ab", "afterburner_path"), ("set.xtu", "xtu_path")):
            row = QHBoxLayout()
            l = QLabel(tr(key))
            l.setObjectName("h2")
            l.setFixedWidth(230)
            e = QLineEdit(read_json(SETTINGS_FILE, {}).get(skey, ""))
            e.editingFinished.connect(lambda k=skey, ed=e: self.save_path(k, ed.text()))
            b = QPushButton(tr("set.browse"))
            b.clicked.connect(lambda _, k=skey, ed=e: self.browse(k, ed))
            row.addWidget(l)
            row.addWidget(e, 1)
            row.addWidget(b)
            self.path_edits[key] = (l, e, b)
            self.paths_card.v.addLayout(row)
        self.body.addWidget(self.paths_card)
        self.mon_card = Card(tr("set.monitor"))
        mr = QHBoxLayout()
        self.mon_spin = QSpinBox()
        self.mon_spin.setRange(1, 10)
        self.mon_spin.setValue(int(read_json(SETTINGS_FILE, {}).get("monitor_interval", 1)))
        self.mon_spin.valueChanged.connect(self.app.set_monitor_interval)
        mr.addWidget(self.mon_spin)
        mr.addStretch()
        self.mon_card.v.addLayout(mr)
        self.body.addWidget(self.mon_card)
        self.data_card = Card(tr("set.data"))
        self.data_lbl = self.data_card.add_text(DATA_DIR, "mono")
        db = QHBoxLayout()
        self.log_btn = QPushButton(tr("set.log"))
        self.log_btn.clicked.connect(self.open_log)
        db.addWidget(self.log_btn)
        db.addStretch()
        self.data_card.v.addLayout(db)
        self.body.addWidget(self.data_card)
        self.danger_card = Card(tr("set.danger"))
        dz = QHBoxLayout()
        self.wipe_btn = QPushButton(tr("set.wipe"))
        self.wipe_btn.setObjectName("danger")
        self.wipe_btn.clicked.connect(self.wipe)
        dz.addWidget(self.wipe_btn)
        dz.addStretch()
        self.danger_card.v.addLayout(dz)
        self.body.addWidget(self.danger_card)
        self.about_card = Card(tr("set.about"))
        self.about_lbl = self.about_card.add_text("", "body")
        self.body.addWidget(self.about_card)
        self.body.addStretch()
        self.retranslate()

    def retranslate(self):
        self.set_header(tr("set.title"), "")
        self.lang_card.title_lbl.setText(tr("set.lang"))
        self.en_btn.setChecked(LANG["code"] == "en")
        self.pt_btn.setChecked(LANG["code"] == "pt")
        for key, (l, e, b) in self.path_edits.items():
            l.setText(tr(key))
            b.setText(tr("set.browse"))
        self.mon_card.title_lbl.setText(tr("set.monitor"))
        self.data_card.title_lbl.setText(tr("set.data"))
        self.log_btn.setText(tr("set.log"))
        self.danger_card.title_lbl.setText(tr("set.danger"))
        self.wipe_btn.setText(tr("set.wipe"))
        self.about_card.title_lbl.setText(tr("set.about"))
        self.about_lbl.setText(tr("set.about_t", APP_VERSION))

    def save_path(self, key, value):
        st = read_json(SETTINGS_FILE, {})
        st[key] = value.strip()
        write_json(SETTINGS_FILE, st)
        self.app.refresh_all()

    def browse(self, key, edit):
        p, _ = QFileDialog.getOpenFileName(self, tr("set.browse"), "", "EXE (*.exe);;All (*)")
        if p:
            edit.setText(p)
            self.save_path(key, p)

    def open_log(self):
        try:
            if IS_WIN:
                os.startfile(LOG_FILE)
            else:
                subprocess.Popen(["xdg-open", LOG_FILE])
        except Exception as e:
            self.app.status(str(e), error=True)

    def wipe(self):
        if QMessageBox.question(self, APP_NAME, tr("set.wipe_q")) == QMessageBox.Yes:
            RUNS.clear()
            self.app.refresh_all()


class OptimizePage(Page):
    """Full scan -> PC score -> fix list with one-click, reversible actions. Decision first: the score and the
    verdict on top, the evidence and the details below."""
    GPU_PREF_TXT = {0: "op.pref0", 1: "op.pref1", 2: "op.pref2"}

    def __init__(self, app):
        super().__init__(app)
        self.scan = load_scan()
        if DEMO and not self.scan:
            self.scan = demo_scan()
        self.worker = None
        self.rows = []
        self._scan_stop = threading.Event()
        row = QHBoxLayout()
        row.setSpacing(14)
        self.score_card = Card(tr("op.score"))
        sc = QHBoxLayout()
        sc.setSpacing(16)
        self.ring = ScoreRing(150)
        sc.addWidget(self.ring, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.verdict = QLabel()
        self.verdict.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.verdict.setWordWrap(True)
        col.addWidget(self.verdict)
        self.scan_meta = sub("")
        col.addWidget(self.scan_meta)
        self.bars = {}
        for c in FIX_CATS:
            b = ScoreBar(tr("fx.cat.%s" % c))
            self.bars[c] = b
            col.addWidget(b)
        col.addStretch()
        sc.addLayout(col, 1)
        self.score_card.v.addLayout(sc)
        row.addWidget(self.score_card, 3)
        self.scan_card = Card(tr("op.scan"))
        self.scan_d = self.scan_card.add_text(tr("op.scan_d"), "sub")
        self.opt = {}
        for key, on in (("net", True), ("junk", True), ("bench", False), ("stress", False)):
            cb = QCheckBox(tr("op.opt.%s" % key))
            cb.setChecked(on)
            self.opt[key] = cb
            self.scan_card.add(cb)
        bb = QHBoxLayout()
        self.scan_btn = QPushButton(tr("op.run"))
        self.scan_btn.setObjectName("primary")
        self.scan_btn.setCursor(Qt.PointingHandCursor)
        self.scan_btn.clicked.connect(self.run_scan)
        self.stop_btn = QPushButton(tr("bench.stop"))
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_scan)
        bb.addWidget(self.scan_btn)
        bb.addWidget(self.stop_btn)
        bb.addStretch()
        self.scan_card.v.addLayout(bb)
        self.prog = QProgressBar()
        self.prog.setFixedHeight(6)
        self.prog.setRange(0, len(SCAN_STEPS))
        self.prog.setValue(0)
        self.scan_card.add(self.prog)
        self.step_lbl = sub("")
        self.scan_card.add(self.step_lbl)
        self.scan_card.v.addStretch()
        row.addWidget(self.scan_card, 2)
        self.body.addLayout(row)

        self.fix_card = Card(tr("op.fixes"))
        tb = QHBoxLayout()
        self.fix_all_btn = QPushButton(tr("op.fix_all"))
        self.fix_all_btn.setObjectName("primary")
        self.fix_all_btn.setCursor(Qt.PointingHandCursor)
        self.fix_all_btn.clicked.connect(self.fix_all_safe)
        self.undo_all_btn = QPushButton(tr("op.undo_all"))
        self.undo_all_btn.setObjectName("danger")
        self.undo_all_btn.clicked.connect(self.undo_everything)
        self.counts = sub("")
        tb.addWidget(self.fix_all_btn)
        tb.addWidget(self.undo_all_btn)
        tb.addSpacing(10)
        tb.addWidget(self.counts, 1)
        self.fix_card.v.addLayout(tb)
        self.seg = SegmentBar([tr("op.all")] + [tr("fx.cat.%s" % c) for c in FIX_CATS])
        self.seg.changed.connect(lambda _: self.render())
        self.fix_card.add(self.seg)
        self.fix_box = QVBoxLayout()
        self.fix_box.setSpacing(8)
        self.fix_card.v.addLayout(self.fix_box)
        self.body.addWidget(self.fix_card)

        self.where = Card(tr("op.where"))
        self.where_d = self.where.add_text(tr("op.where_d"), "sub")
        self.games_tbl = table(["", "", "", ""], stretch=0, min_h=160)
        self.games_tbl.setColumnWidth(1, 90)
        self.games_tbl.setColumnWidth(2, 110)
        self.games_tbl.setColumnWidth(3, 190)
        self.where.add(self.games_tbl)
        gb = QHBoxLayout()
        self.pin_btn = QPushButton(tr("op.pin_all"))
        self.pin_btn.setObjectName("primary")
        self.pin_btn.clicked.connect(self.pin_all)
        self.add_game_btn = QPushButton(tr("op.add_game"))
        self.add_game_btn.clicked.connect(self.add_game_exe)
        self.gfx_btn = QPushButton(tr("op.gpu_settings"))
        self.gfx_btn.clicked.connect(lambda: open_target("ms-settings:display-advancedgraphics"))
        for b in (self.pin_btn, self.add_game_btn, self.gfx_btn):
            b.setCursor(Qt.PointingHandCursor)
            gb.addWidget(b)
        gb.addStretch()
        self.where.v.addLayout(gb)
        self.drives_lbl = h2(tr("op.drives"))
        self.where.add(self.drives_lbl)
        self.drive_box = QVBoxLayout()
        self.drive_box.setSpacing(6)
        self.where.v.addLayout(self.drive_box)
        sb = QHBoxLayout()
        self.startup_lbl = sub("")
        sb.addWidget(self.startup_lbl, 1)
        self.startup_btn = QPushButton(tr("op.open_startup"))
        self.startup_btn.clicked.connect(lambda: self.app.goto_page("cleaner", 1))
        sb.addWidget(self.startup_btn)
        self.where.v.addLayout(sb)
        self.body.addWidget(self.where)

        self.at_card = Card(tr("op.at"))
        self.at_d = self.at_card.add_text(tr("fx.autotune.h"), "sub")
        ab = QHBoxLayout()
        self.at_btn = QPushButton(tr("op.at_run"))
        self.at_btn.setObjectName("primary")
        self.at_btn.setCursor(Qt.PointingHandCursor)
        self.at_btn.clicked.connect(self.run_autotune)
        ab.addWidget(self.at_btn)
        self.at_status = sub("")
        ab.addWidget(self.at_status, 1)
        self.at_card.v.addLayout(ab)
        self.at_tbl = table(["", "", "", "", ""], stretch=0, min_h=140)
        for i, w in enumerate((0, 110, 110, 110, 150)):
            if w:
                self.at_tbl.setColumnWidth(i, w)
        self.at_card.add(self.at_tbl)
        self.body.addWidget(self.at_card)

        self.det_card = Card(tr("op.details"))
        self.det = QLabel()
        self.det.setObjectName("mono")
        self.det.setWordWrap(True)
        self.det.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.det_card.add(self.det)
        self.body.addWidget(self.det_card)
        self.body.addStretch()
        self.retranslate()

    # ---- text -------------------------------------------------------------------------------------
    def retranslate(self):
        self.set_header(tr("op.title"), tr("op.sub"))
        for card, key in ((self.score_card, "op.score"), (self.scan_card, "op.scan"), (self.fix_card, "op.fixes"),
                          (self.where, "op.where"), (self.at_card, "op.at"), (self.det_card, "op.details")):
            card.title_lbl.setText(tr(key))
        self.scan_d.setText(tr("op.scan_d"))
        for key, cb in self.opt.items():
            cb.setText(tr("op.opt.%s" % key))
        self.scan_btn.setText(tr("op.run"))
        self.stop_btn.setText(tr("bench.stop"))
        self.fix_all_btn.setText(tr("op.fix_all"))
        self.undo_all_btn.setText(tr("op.undo_all"))
        self.seg.set_labels([tr("op.all")] + [tr("fx.cat.%s" % c) for c in FIX_CATS])
        for c, b in self.bars.items():
            b.set(b.value, b.text, tr("fx.cat.%s" % c))
        self.where_d.setText(tr("op.where_d"))
        self.games_tbl.setHorizontalHeaderLabels([tr("op.col.game"), tr("op.col.store"), tr("op.col.drive"), tr("op.col.gpu")])
        self.pin_btn.setText(tr("op.pin_all"))
        self.add_game_btn.setText(tr("op.add_game"))
        self.gfx_btn.setText(tr("op.gpu_settings"))
        self.drives_lbl.setText(tr("op.drives"))
        self.startup_btn.setText(tr("op.open_startup"))
        self.at_d.setText(tr("fx.autotune.h"))
        self.at_btn.setText(tr("op.at_run"))
        self.at_tbl.setHorizontalHeaderLabels([tr("op.col.cfg"), "GFLOPS", tr("op.col.mhz"), tr("op.col.limit"), tr("op.col.result")])
        self.render()

    def refresh(self):
        self.render()

    # ---- rendering -----------------------------------------------------------------------------------
    def render(self):
        scan = self.scan
        clear_layout(self.fix_box)
        self.rows = []
        states = self.app.states
        if not scan:
            self.ring.set(None, tr("op.score_cap"))
            self.verdict.setText(tr("op.no_scan"))
            self.scan_meta.setText(tr("op.no_scan_d"))
            for c, b in self.bars.items():
                b.set(None, "--")
            self.counts.setText("")
            self.fix_box.addWidget(sub(tr("op.no_scan_d")))
            self.games_tbl.setRowCount(0)
            clear_layout(self.drive_box)
            self.startup_lbl.setText("")
            self.det.setText("")
            self.fix_all_btn.setEnabled(False)
            self.render_autotune()
            return
        sc = score_scan(scan, states)
        self.ring.set(sc["total"], tr("op.score_cap"))
        self.verdict.setText(score_verdict(sc["total"]))
        self.scan_meta.setText(tr("op.meta", scan.get("when") or "?", scan.get("took_s") or 0))
        for c, b in self.bars.items():
            v = sc["sub"].get(c)
            b.set(v, tr("op.not_tested") if v is None else None)
        fixes = scan.get("fixes") or []
        idx = self.seg.index()
        cat = None if idx == 0 else FIX_CATS[idx - 1]
        st = {id(r): fix_state(r, states) for r in fixes}
        n_applied = sum(1 for r in fixes if st[id(r)] in ("applied", "done"))
        n_safe = sum(1 for r in fixes if r.get("safe") and st[id(r)] in ("open", "partial"))
        n_guided = sum(1 for r in fixes if st[id(r)] == "guided")
        self.counts.setText(tr("op.counts", len(fixes), n_applied, n_safe, n_guided))
        self.fix_all_btn.setEnabled(n_safe > 0 and not self._busy())
        shown = [r for r in fixes if cat is None or r["cat"] == cat]
        if not shown:
            self.fix_box.addWidget(sub(tr("op.none_here")))
        for r in shown:
            row = FixRow(r, self.on_fix, states)
            self.rows.append(row)
            self.fix_box.addWidget(row)
        self.render_where()
        self.render_autotune()
        self.det.setText(self.details_text())

    def render_where(self):
        scan = self.scan or {}
        games = scan.get("games") or []
        hybrid = (scan.get("gpu") or {}).get("hybrid")
        self.games_tbl.setRowCount(len(games))
        for i, g in enumerate(games):
            pref = gpu_pref_get(g["exe"])
            g["gpu_pref"] = pref
            it = QTableWidgetItem(g["name"])
            it.setToolTip(g["exe"])
            self.games_tbl.setItem(i, 0, it)
            self.games_tbl.setItem(i, 1, QTableWidgetItem(g.get("source") or ""))
            self.games_tbl.setItem(i, 2, QTableWidgetItem(("%s: %s" % (g.get("drive"), g.get("media") or "")).strip(": ") if g.get("drive") else ""))
            pit = QTableWidgetItem(tr(self.GPU_PREF_TXT.get(pref, "op.pref0")))
            pit.setForeground(QColor(C["accent"] if pref == 2 else (C["warn"] if hybrid else C["muted"])))
            self.games_tbl.setItem(i, 3, pit)
        self.pin_btn.setEnabled(bool(games) and not self._busy())
        clear_layout(self.drive_box)
        for d in (scan.get("storage") or {}).get("drives") or []:
            self.drive_box.addWidget(DriveBar(d))
        su = scan.get("startup") or []
        on = [e for e in su if e.get("enabled")]
        flagged = [e for e in on if e.get("verdict") == "off"]
        self.startup_lbl.setText(tr("op.startup_line", len(su), len(on), len(flagged)))

    def render_autotune(self):
        at = read_json(SETTINGS_FILE, {}).get("autotune")
        self.at_tbl.setVisible(bool(at))
        if not at:
            self.at_tbl.setRowCount(0)
            if not self._busy():
                self.at_status.setText(tr("op.at_never"))
            return
        rows = at.get("results") or []
        self.at_tbl.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [tr("at.cfg.%s" % r.get("key")), fmt(r.get("gflops")), fmt(r.get("mhz"), 0), fmt(r.get("limit"), 1),
                    tr("op.at_winner") if r.get("key") == at.get("winner") else (tr("op.at_skipped") if r.get("skipped") else "")]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 4 and v:
                    it.setForeground(QColor(C["accent"]))
                self.at_tbl.setItem(i, j, it)
        if not self._busy():
            if at.get("untestable"):
                self.at_status.setText(tr("op.at_last_none", at.get("when") or "?"))
            elif at.get("winner") == "current":
                self.at_status.setText(tr("op.at_last_keep", at.get("when") or "?", at.get("gain") or 0.0, at.get("bar") or 3.0))
            else:
                self.at_status.setText(tr("op.at_last", at.get("when") or "?", tr("at.cfg.%s" % at.get("winner")), at.get("gain") or 0.0))

    def details_text(self):
        s = self.scan or {}
        L = []
        for d in s.get("displays") or []:
            L.append("%s  %s  %dx%d @ %d Hz (max %d Hz)" % (tr("op.d.display"), d.get("name"), d.get("width") or 0, d.get("height") or 0,
                                                              d.get("hz") or 0, d.get("max_hz") or 0))
        pw = s.get("power") or {}
        src = pw.get("source") or {}
        L.append("%s  %s  |  %s %s  |  AC %s%s" % (tr("op.d.power"), (pw.get("plan") or [None, "?"])[1], tr("op.d.mode"), pw.get("overlay"),
                                                  tr("ui.yes") if src.get("on_ac") else tr("ui.no"),
                                                  ("  |  %s %s%%" % (tr("op.d.battery"), src["battery"])) if src.get("battery") is not None else ""))
        g = s.get("gpu") or {}
        if g.get("names"):
            L.append("%s  %s%s  |  driver %s (%s d)" % (tr("op.d.gpu"), " + ".join(g["names"]), "  (hybrid)" if g.get("hybrid") else "",
                                                      s.get("driver_date") or "?", s.get("driver_age") if s.get("driver_age") is not None else "?"))
        sec = s.get("security") or {}
        L.append("%s  VBS %s  |  %s %s" % (tr("op.d.security"), {2: "running", 1: "enabled", 0: "off"}.get(sec.get("vbs"), "?"),
                                          tr("op.d.hvci"), tr("ui.yes") if sec.get("hvci") else tr("ui.no")))
        lat = s.get("latency") or {}
        L.append("%s  timer %s ms  |  sleep(1) p99 %s ms  |  DPC %s%%  |  IRQ %s%%" % (
            tr("op.d.latency"), fmt(lat.get("timer_res_ms"), 3), fmt(lat.get("sleep1_p99"), 2), fmt(lat.get("dpc_pct"), 2), fmt(lat.get("irq_pct"), 2)))
        bg = s.get("background") or {}
        L.append("%s  CPU %s%%  |  RAM %s%% (%s GB %s)  |  %s" % (
            tr("op.d.background"), fmt(bg.get("cpu_total"), 0), fmt(bg.get("ram_pct"), 0), fmt(bg.get("ram_avail_gb")), tr("cl.free"),
            ", ".join("%s %.1f%%" % (r["name"], r["cpu"]) for r in (bg.get("top_cpu") or [])[:4])))
        net = s.get("network") or {}
        if net and not net.get("skipped"):
            parts = []
            for k in ("gateway", "cloudflare", "google"):
                p = (net.get("ping") or {}).get(k)
                if p and p.get("avg") is not None:
                    parts.append("%s %s ms (jitter %s, %s%% loss)" % (k, fmt(p.get("avg")), fmt(p.get("jitter")), fmt(p.get("loss"), 0)))
            wf = net.get("wifi") or {}
            if wf:
                parts.append("Wi-Fi %s%% %s GHz 802.11%s" % (wf.get("signal"), wf.get("band"), wf.get("radio") or ""))
            L.append("%s  %s" % (tr("op.d.network"), "  |  ".join(parts) or tr("ui.na")))
        for d in (s.get("storage") or {}).get("drives") or []:
            extra = ", ".join(x for x in (d.get("media"), d.get("bus"), d.get("health"),
                                          ("wear %s%%" % d["wear"]) if d.get("wear") is not None else None,
                                          ("%s C" % d["temp"]) if d.get("temp") else None) if x)
            L.append("%s  %s  %s %s / %s  %s" % (tr("op.d.drive"), d.get("letter"), fmt_bytes(d.get("free")), tr("cl.free"),
                                                fmt_bytes(d.get("total")), ("(%s)" % extra) if extra else ""))
        st = s.get("stress_ref")
        if st:
            v, sm = st.get("verdicts") or {}, st.get("summary") or {}
            L.append("%s  %s  %s %ss  |  %s  |  CPU %s %s%%  |  GPU %s" % (
                tr("op.d.stress"), st.get("when"), st.get("kind"), st.get("seconds"), v.get("stability"), v.get("cpu") or "",
                fmt(sm.get("cpu_eff_p_mhz_drop", sm.get("cpu_eff_mhz_drop"))), v.get("gpu", "")))
        return "\n".join(L)

    # ---- actions --------------------------------------------------------------------------------------
    def _busy(self):
        return bool(self.worker and self.worker.isRunning())

    def _start(self, fn, done, busy_row=None):
        if self._busy():
            self.app.status(tr("op.busy"), error=True)
            return False
        if busy_row is not None:
            busy_row.set_busy(True)
        self.worker = FnWorker(fn)
        self.worker.progress.connect(lambda m: self.app.status(m))
        self.worker.done.connect(done)
        self.worker.failed.connect(lambda e: (self.app.status(e, error=True), self._after()))
        self.worker.start()
        return True

    def _after(self, msg=None, error=False):
        self.app.states = tweak_states()
        if msg:
            self.app.status(msg, error=error)
        self.app.refresh_all()

    def _row_for(self, rec):
        return next((r for r in self.rows if r.rec is rec), None)

    def on_fix(self, rec, mode):
        a = rec.get("action") or {}
        t = a.get("type")
        row = self._row_for(rec)
        if mode == "undo":
            self._start(lambda progress: undo_fix(rec), lambda errs: self._after("; ".join(errs) if errs else tr("fx.undone"), bool(errs)), row)
            return
        if t in ("tweaks", "fixes"):
            if rec.get("risk") == "med" and not confirm(self, tr("op.confirm_risky", fix_text(rec)[0])):
                return
            self._start(lambda progress: apply_fix(rec, progress),
                        lambda errs: self._after(("; ".join(errs)) if errs else (tr("ui.dry_note") if DRY_RUN else tr("fx.applied_msg")), bool(errs)), row)
        elif t == "clean":
            if not confirm(self, tr("op.confirm_clean", fix_text(rec)[1])):
                return

            def done(res):
                rec["done"] = True
                save_scan(self.scan)
                self._after(tr("cl.cleaned", fmt_bytes(res.get("freed")), res.get("deleted", 0), res.get("skipped", 0)))
            ids = [i for i in (a.get("ids") or CLEAN_DEFAULT) if i != "recycle" and not CLEAN_BY_ID.get(i, {}).get("privacy")]
            self._start(lambda progress: clean_run(ids, progress), done, row)
        elif t == "goto":
            self.app.goto_page(a.get("page"), a.get("tab"))
        elif t == "open":
            open_target(a.get("target"))
        elif t == "app":
            if not launch_appid(a.get("appid")):
                self.app.status(tr("op.app_fail", a.get("name") or ""), error=True)
        elif t == "autotune":
            self.run_autotune()

    def fix_all_safe(self):
        fixes = (self.scan or {}).get("fixes") or []
        n = sum(1 for r in fixes if r.get("safe") and fix_state(r, self.app.states) in ("open", "partial"))
        if not n or not confirm(self, tr("op.confirm_all", n)):
            return

        def done(res):
            rp = res.get("restore_point")
            rp_txt = tr("op.rp_ok") if rp and rp[0] else tr("op.rp_skip", ((rp[1] if rp else "") or tr("op.rp_unknown"))[:120])
            msg = tr("op.all_done", res.get("applied", 0), rp_txt)
            if res.get("reboot"):
                msg += "  " + tr("op.reboot_note")
            if res.get("errors"):
                msg += "  |  " + "; ".join(res["errors"][:3])
            self._after(msg, bool(res.get("errors")))
        self._start(lambda progress: apply_all_safe(fixes, progress), done)

    def undo_everything(self):
        if not confirm(self, tr("op.confirm_undo_all")):
            return
        self._start(lambda progress: restore_everything(progress),
                    lambda res: self._after(tr("op.undo_done", res[1]) + (("  |  " + "; ".join(res[2][:3])) if res[2] else ""), bool(res[2])))

    def run_scan(self):
        if self._busy():
            return
        opts = {k: cb.isChecked() for k, cb in self.opt.items()}
        self._scan_stop = threading.Event()
        self.scan_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.prog.setValue(0)
        self.step_lbl.setText(tr("op.starting"))
        self.worker = FnWorker(lambda progress: full_scan(opts, progress=progress, stop=self._scan_stop.is_set, hw=self.app.hw))
        self.worker.progress.connect(self._scan_step)
        self.worker.done.connect(self._scan_done)
        self.worker.failed.connect(self._scan_failed)
        self.worker.start()

    def stop_scan(self):
        self._scan_stop.set()
        self.step_lbl.setText(tr("op.stopping"))

    def _scan_step(self, key):
        i = SCAN_STEPS.index(key) if key in SCAN_STEPS else 0
        self.prog.setValue(i + 1)
        self.step_lbl.setText(tr("op.step", i + 1, len(SCAN_STEPS), tr("scan.step.%s" % key)))

    def _scan_failed(self, e):
        self.scan_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.step_lbl.setText(e)
        self.app.status(e, error=True)

    def _scan_done(self, scan):
        self.scan_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.prog.setValue(len(SCAN_STEPS))
        if not scan:
            self.step_lbl.setText(tr("op.stopped"))
            return
        self.scan = scan
        self.step_lbl.setText(tr("op.scan_done", scan.get("took_s") or 0, len(scan.get("fixes") or [])))
        self._after(tr("op.scan_done", scan.get("took_s") or 0, len(scan.get("fixes") or [])))

    def pin_all(self):
        games = [g for g in (self.scan or {}).get("games") or [] if gpu_pref_get(g["exe"]) != 2]
        if not games:
            self.app.status(tr("op.pin_none"))
            return
        rec = _fx("gpu_pref", "setup", "med", (len(games), ""), {"type": "fixes", "fixes": [
            {"kind": "gpu", "target": g["exe"], "kw": {"pref": 2, "name": g["name"]}} for g in games]}, safe=True)
        self._start(lambda progress: apply_fix(rec, progress),
                    lambda errs: self._after("; ".join(errs) if errs else tr("op.pinned", len(games)), bool(errs)))

    def add_game_exe(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("op.add_game"), "", "EXE (*.exe)")
        if not path:
            return
        path = os.path.normpath(path)
        st = read_json(SETTINGS_FILE, {})
        items = st.get("custom_games", [])
        if path not in items:
            items.append(path)
        st["custom_games"] = items
        write_json(SETTINGS_FILE, st)
        if self.scan is not None:
            self.scan.setdefault("games", []).append({"name": os.path.splitext(os.path.basename(path))[0], "exe": path, "source": "custom",
                                                      "appid": "", "folder": os.path.dirname(path), "gpu_pref": gpu_pref_get(path),
                                                      "drive": path[:1].upper() if re.match(r"^[A-Za-z]:", path) else "", "media": None})
            save_scan(self.scan)
        self.render()

    def run_autotune(self):
        if self._busy():
            return
        if not DEMO and not confirm(self, tr("op.confirm_at")):
            return
        self.at_btn.setEnabled(False)
        self.at_status.setText(tr("op.at_running"))

        def done(res):
            self.at_btn.setEnabled(True)
            if res.get("untestable"):
                msg = tr("op.at_done_none")
            elif res.get("winner") == "current":
                msg = tr("op.at_done_keep", res.get("gain") or 0.0, res.get("bar") or 3.0)
            else:
                msg = tr("op.at_done", tr("at.cfg.%s" % res.get("winner")), res.get("gain") or 0.0)
            self._after(msg)
        self.worker = FnWorker(lambda progress: autotune_power(progress))
        self.worker.progress.connect(lambda m: self.at_status.setText(m))
        self.worker.done.connect(done)
        self.worker.failed.connect(lambda e: (self.at_btn.setEnabled(True), self.at_status.setText(e)))
        self.worker.start()

    def shutdown(self):
        self._scan_stop.set()


class StressPage(Page):
    """Stress tests with live telemetry and a verdict (stability, CPU sustain, GPU limit reason)."""
    DURATIONS = [60, 180, 300, 600, 1200, 1800, 3600]
    TILES = [("cpu", "sp.t.cpu", "%", "%.0f"), ("cpu_eff_p_mhz", "sp.t.pclk", " MHz", "%.0f"), ("cpu_limit_pct", "sp.t.limit", "%", "%.0f"),
             ("tz_max_c", "sp.t.tz", " C", "%.0f"), ("gflops", "sp.t.gflops", "", "%.0f"), ("gpu_util", "sp.t.gpu", "%", "%.0f"),
             ("gpu_clock", "sp.t.gclk", " MHz", "%.0f"), ("gpu_temp", "sp.t.gtemp", " C", "%.0f"), ("gpu_power", "sp.t.gpow", " W", "%.0f"),
             ("errors", "sp.t.err", "", "%.0f")]

    def __init__(self, app):
        super().__init__(app)
        self.worker = None
        self.seconds = 180
        if DEMO and not load_stress():
            save_stress(demo_stress_record("cpu", 60))
            save_stress(demo_stress_record("combo", 180))
        self.ctl = Card(tr("sp.test"))
        self.seg = SegmentBar([tr("sp.kind.%s" % k) for k in STRESS_KINDS])
        self.seg.set_index(3, emit=False)
        self.seg.changed.connect(lambda _: self._kind_text())
        self.ctl.add(self.seg)
        self.kind_d = self.ctl.add_text("", "sub")
        row = QHBoxLayout()
        self.l_dur = h2(tr("sp.duration"))
        row.addWidget(self.l_dur)
        self.dur = QComboBox()
        for s in self.DURATIONS:
            self.dur.addItem("%d min" % (s // 60), s)
        self.dur.setCurrentIndex(1)
        row.addWidget(self.dur)
        row.addSpacing(12)
        self.start_btn = QPushButton(tr("sp.start"))
        self.start_btn.setObjectName("primary")
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton(tr("bench.stop"))
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        row.addWidget(self.start_btn)
        row.addWidget(self.stop_btn)
        row.addStretch()
        self.ctl.v.addLayout(row)
        self.prog = QProgressBar()
        self.prog.setFixedHeight(6)
        self.prog.setRange(0, 100)
        self.prog.setValue(0)
        self.ctl.add(self.prog)
        self.status_lbl = sub("")
        self.ctl.add(self.status_lbl)
        self.warn_lbl = sub("")
        self.warn_lbl.setStyleSheet("color: %s;" % C["warn"])
        self.ctl.add(self.warn_lbl)
        self.body.addWidget(self.ctl)

        self.live_card = Card(tr("sp.live"))
        grid = QGridLayout()
        grid.setSpacing(8)
        self.tiles = {}
        for i, (key, lab, unit, f) in enumerate(self.TILES):
            t = StatTile(tr(lab), unit, spark=True, size=20)
            t.setMinimumWidth(120)
            t.spark.vmin = 0
            self.tiles[key] = (t, lab, f)
            grid.addWidget(t, i // 5, i % 5)
        self.live_card.v.addLayout(grid)
        self.body.addWidget(self.live_card)

        self.charts_card = Card(tr("sp.charts"))
        self.ch_clk = LineChart([("cpu_eff_p_mhz", "P-core MHz", C["accent"], "l"), ("cpu_eff_mhz", "CPU MHz", C["cyan"], "l"),
                                 ("gpu_clock", "GPU MHz", C["warn"], "l")], left=(0, None))
        self.ch_tmp = LineChart([("tz_max_c", "Zone C", C["danger"], "l"), ("gpu_temp", "GPU C", C["warn"], "l"),
                                 ("cpu_limit_pct", "Limit %", C["cyan"], "r"), ("gpu_power", "GPU W", C["accent"], "r")],
                                left=(20, 100), right=(0, None))
        self.ch_work = LineChart([("gflops", "GFLOPS", C["accent"], "l"), ("gpu_fps", "GPU FPS", C["warn"], "r"),
                                  ("ram_gbs", "RAM GB/s", C["cyan"], "r")], left=(0, None), right=(0, None))
        self.ch_lbls = []
        for key, ch in (("sp.ch.clk", self.ch_clk), ("sp.ch.tmp", self.ch_tmp), ("sp.ch.work", self.ch_work)):
            lbl = h2(tr(key))
            self.ch_lbls.append((lbl, key))
            self.charts_card.add(lbl)
            self.charts_card.add(ch)
        self.body.addWidget(self.charts_card)

        self.res_card = Card(tr("sp.result"))
        self.res_head = QLabel()
        self.res_head.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.res_head.setWordWrap(True)
        self.res_card.add(self.res_head)
        self.chip_row = QHBoxLayout()
        self.chip_row.setSpacing(6)
        self.res_card.v.addLayout(self.chip_row)
        self.res_grid = QGridLayout()
        self.res_grid.setSpacing(8)
        self.res_card.v.addLayout(self.res_grid)
        self.res_info = self.res_card.add_text("", "sub")
        self.res_fix = QVBoxLayout()
        self.res_fix.setSpacing(8)
        self.res_card.v.addLayout(self.res_fix)
        self.body.addWidget(self.res_card)

        self.hist_card = Card(tr("sp.history"))
        self.hist = table(["", "", "", "", "", "", "", ""], stretch=4, min_h=200)
        for i, w in enumerate((150, 120, 80, 90, 0, 130, 100, 80)):
            if w:
                self.hist.setColumnWidth(i, w)
        self.hist.itemSelectionChanged.connect(self._hist_pick)
        self.hist_card.add(self.hist)
        self.body.addWidget(self.hist_card)
        self.body.addStretch()
        self.retranslate()
        last = load_stress()
        if last:
            self.show_record(last[-1])

    def retranslate(self):
        self.set_header(tr("sp.title"), tr("sp.sub"))
        for card, key in ((self.ctl, "sp.test"), (self.live_card, "sp.live"), (self.charts_card, "sp.charts"),
                          (self.res_card, "sp.result"), (self.hist_card, "sp.history")):
            card.title_lbl.setText(tr(key))
        self.seg.set_labels([tr("sp.kind.%s" % k) for k in STRESS_KINDS])
        self.l_dur.setText(tr("sp.duration"))
        self.start_btn.setText(tr("sp.start"))
        self.stop_btn.setText(tr("bench.stop"))
        for key, (t, lab, f) in self.tiles.items():
            t.lbl.setText(tr(lab))
        for lbl, key in self.ch_lbls:
            lbl.setText(tr(key))
        self.hist.setHorizontalHeaderLabels([tr("bench.col.when"), tr("sp.col.test"), tr("sp.col.time"), tr("sp.col.stab"),
                                             tr("sp.col.cpu"), tr("sp.col.gpu"), tr("sp.col.peak"), "GFLOPS"])
        self._kind_text()
        self.refresh()

    def _kind(self):
        return STRESS_KINDS[self.seg.index()]

    def _kind_text(self):
        k = self._kind()
        self.kind_d.setText(tr("sp.kind.%s_d" % k))
        warns = []
        if k in ("cpu", "combo", "full", "ram") and not numpy_available():
            warns.append(tr("sp.no_numpy"))
        if k in ("gpu", "combo", "full"):
            warns.append(tr("sp.gpu_note"))
        src = power_source()
        if self.app.hw.get("laptop") and src.get("on_ac") is False:
            warns.append(tr("sp.battery"))
        self.warn_lbl.setText("  ".join(warns))
        self.warn_lbl.setVisible(bool(warns))

    def refresh(self):
        items = list(reversed(load_stress()))
        self.hist.blockSignals(True)
        self.hist.setRowCount(len(items))
        for i, r in enumerate(items):
            s, v = r.get("summary") or {}, r.get("verdicts") or {}
            peak = max([x for x in (s.get("tz_max_c_max") if not s.get("tz_static") else None, s.get("gpu_temp_max")) if x] or [0])
            vals = [r.get("when", ""), tr("sp.kind.%s" % r.get("kind", "cpu")), "%d s" % (r.get("duration") or r.get("seconds") or 0),
                    tr("sp.vs.%s" % v.get("stability", "pass")), tr("sp.vs.cpu_%s" % v["cpu"]) if v.get("cpu") else "",
                    tr("sp.vs.gpu_%s" % v["gpu"]) if v.get("gpu") else "", ("%.0f C" % peak) if peak else "", fmt(s.get("gflops_avg"), 0)]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if j == 0:
                    it.setData(Qt.UserRole, len(items) - 1 - i)
                if j == 3:
                    it.setForeground(QColor(C["accent"] if v.get("stability") == "pass" else C["danger"]))
                self.hist.setItem(i, j, it)
        self.hist.blockSignals(False)

    def _hist_pick(self):
        rows = {i.row() for i in self.hist.selectedIndexes()}
        if not rows:
            return
        it = self.hist.item(min(rows), 0)
        items = load_stress()
        idx = it.data(Qt.UserRole) if it else None
        if idx is not None and 0 <= idx < len(items):
            self.show_record(items[idx])

    # ---- running ----------------------------------------------------------------------------------
    def start(self):
        if self.worker and self.worker.isRunning():
            return
        self.seconds = int(self.dur.currentData())
        kind = self._kind()
        for ch in (self.ch_clk, self.ch_tmp, self.ch_work):
            ch.clear()
        for key, (t, lab, f) in self.tiles.items():
            t.set(None)
            if t.spark:
                t.spark.values = []
        self.prog.setValue(0)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.seg.setEnabled(False)
        self.status_lbl.setText(tr("sp.running", tr("sp.kind.%s" % kind), self.seconds // 60))
        self.worker = StressWorker(kind, self.seconds)
        self.worker.tick.connect(self.on_tick)
        self.worker.note.connect(lambda m: self.status_lbl.setText(m))
        self.worker.done.connect(self.on_done)
        self.worker.start()

    def stop(self):
        if self.worker:
            self.worker.stop()
            self.status_lbl.setText(tr("sp.stopping"))

    def on_tick(self, s):
        if s.get("phase") == "idle":
            return
        for ch in (self.ch_clk, self.ch_tmp, self.ch_work):
            ch.push(s)
        for key, (t, lab, f) in self.tiles.items():
            if s.get(key) is not None:
                t.set(s.get(key), f)
        t = s.get("t") or 0
        self.prog.setValue(int(100.0 * t / max(1, self.seconds)))
        self.status_lbl.setText(tr("sp.progress", t, self.seconds, s.get("errors") or 0))

    def on_done(self, rec):
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.seg.setEnabled(True)
        if rec.get("error"):
            self.status_lbl.setText(rec["error"])
            self.app.status(rec["error"], error=True)
            return
        self.prog.setValue(100)
        self.status_lbl.setText(tr("sp.saved"))
        self.show_record(rec)
        self.refresh()
        self.app.status(tr("sp.saved"))

    # ---- result -----------------------------------------------------------------------------------
    def show_record(self, rec):
        s, v = rec.get("summary") or {}, rec.get("verdicts") or {}
        samples = [x for x in rec.get("samples") or [] if x.get("phase") != "idle"]
        if not (self.worker and self.worker.isRunning()):
            for ch in (self.ch_clk, self.ch_tmp, self.ch_work):
                ch.set_samples(samples)
            if samples:
                last = samples[-1]
                for key, (t, lab, f) in self.tiles.items():
                    if t.spark:
                        t.spark.values = []
                        for x in samples[-60:]:
                            if x.get(key) is not None:
                                t.spark.push(x.get(key))
                    val = last.get(key)
                    t.set_text(((f % val) + t.unit) if isinstance(val, (int, float)) else "--")
        self.res_head.setText(tr("sp.head", rec.get("when", ""), tr("sp.kind.%s" % rec.get("kind", "cpu")),
                                 rec.get("duration") or rec.get("seconds") or 0))
        clear_layout(self.chip_row)
        stab = v.get("stability", "pass")
        self.chip_row.addWidget(Chip(tr("sp.v.%s" % stab), "accent" if stab == "pass" else "danger"))
        if v.get("cpu"):
            self.chip_row.addWidget(Chip(tr("sp.v.cpu_%s" % v["cpu"]), {"none": "accent", "mild": "warn", "heavy": "danger"}.get(v["cpu"], "dim")))
        if v.get("gpu"):
            self.chip_row.addWidget(Chip(tr("sp.v.gpu_%s" % v["gpu"]), {"ok": "accent", "power": "cyan", "thermal": "danger", "igpu": "danger",
                                                                          "drop": "warn", "low": "warn"}.get(v["gpu"], "dim")))
        if v.get("cpu_acpi_throttle"):
            self.chip_row.addWidget(Chip(tr("sp.v.acpi"), "danger"))
        self.chip_row.addStretch()
        clear_layout(self.res_grid)
        tz = s.get("tz_max_c_max")
        tz_txt = tr("sp.tz_static") if s.get("tz_static") else (("%.0f C" % tz) if tz else tr("ui.na"))
        cells = [("sp.r.cpu_start", fmt(s.get("cpu_eff_p_mhz_early", s.get("cpu_eff_mhz_early")), 0, " MHz")),
                 ("sp.r.cpu_end", fmt(s.get("cpu_eff_p_mhz_late", s.get("cpu_eff_mhz_late")), 0, " MHz")),
                 ("sp.r.drop", fmt(s.get("cpu_eff_p_mhz_drop", s.get("cpu_eff_mhz_drop", s.get("gflops_drop"))), 1, "%")),
                 ("sp.r.gflops", fmt(s.get("gflops_avg"), 0)),
                 ("sp.r.limit", fmt(s.get("cpu_limit_pct_avg"), 0, "%")),
                 ("sp.r.tz", tz_txt),
                 ("sp.r.gclk", fmt(s.get("gpu_clock_avg"), 0, " MHz")),
                 ("sp.r.gtemp", fmt(s.get("gpu_temp_max"), 0, " C")),
                 ("sp.r.gpow", fmt(s.get("gpu_power_avg"), 0, " W")),
                 ("sp.r.errors", "%d / %d / %d" % (s.get("cpu_errors", 0), s.get("ram_errors", 0), s.get("gpu_errors", 0)))]
        for i, (key, val) in enumerate(cells):
            t = StatTile(tr(key), spark=False, size=18)
            t.setMinimumWidth(120)
            t.set_text(val)
            self.res_grid.addWidget(t, i // 5, i % 5)
        info = []
        gi = rec.get("gpu_info") or {}
        if gi.get("renderer"):
            info.append(tr("sp.renderer", gi.get("renderer")))
        if rec.get("workers"):
            info.append(tr("sp.workers", rec.get("workers_seen") or rec.get("workers"), tr("sp.np_yes") if rec.get("numpy") else tr("sp.np_no"),
                           tr("sp.exact") if rec.get("exact", True) else tr("sp.tolerant")))
        if rec.get("ram_tested_mb"):
            info.append(tr("sp.ram_tested", rec["ram_tested_mb"] / 1024.0))
        for n in (rec.get("notes") or [])[:3]:
            info.append(str(n))
        self.res_info.setText("\n".join(info))
        clear_layout(self.res_fix)
        fixes = stress_fixes(rec, bool(self.app.hw.get("laptop")))
        if not fixes:
            self.res_fix.addWidget(sub(tr("sp.all_good")))
        for r in fixes:
            if r["key"] == "no_stress":
                continue
            self.res_fix.addWidget(FixRow(r, self._fix_action))

    def _fix_action(self, rec, mode):
        a = rec.get("action") or {}
        if a.get("type") == "goto":
            self.app.goto_page(a.get("page"), a.get("tab"))
        elif a.get("type") == "open":
            open_target(a.get("target"))

    def shutdown(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(15000)


class AutoLabel(QLabel):
    """A dim status line that takes no space while it has nothing to say."""
    def __init__(self):
        super().__init__("")
        self.setObjectName("sub")
        self.setWordWrap(True)
        self.setVisible(False)

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))


class CleanerPage(Page):
    """CCleaner-style tools: junk files, startup apps, programs, disk usage, background services."""
    TABS = ["junk", "startup", "programs", "disk", "services"]
    VERDICT_CHIP = {"off": ("cl.v.off", "warn"), "keep": ("cl.v.keep", "accent"), None: ("cl.v.you", "dim"), "maybe": ("cl.v.you", "dim")}

    def __init__(self, app):
        super().__init__(app)
        self.worker = None
        self.analysis = {}
        self._loaded = set()
        self._stop = threading.Event()
        self.entries = []
        self.programs = []
        self.appx = []
        self.disk = None
        self.disk_root = os.path.expanduser("~")
        self.seg = SegmentBar([tr("cl.tab.%s" % t) for t in self.TABS])
        self.seg.changed.connect(self.show_tab)
        self.body.addWidget(self.seg)
        self.panes = []
        for build in (self._build_junk, self._build_startup, self._build_programs, self._build_disk, self._build_services):
            w = QWidget()
            w.setObjectName("pane")
            w.setStyleSheet("QWidget#pane { background: transparent; }")
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(14)
            build(v)
            self.panes.append(w)
            self.body.addWidget(w)
        self.body.addStretch()
        self.retranslate()
        self.show_tab(0)
        if DEMO:
            self.analysis = clean_analyze(None)
            self.render_junk()

    # ---- builders ---------------------------------------------------------------------------------
    def _build_junk(self, v):
        self.j_sum = Card(tr("cl.summary"))
        top = QHBoxLayout()
        self.j_total = QLabel("--")
        self.j_total.setObjectName("big")
        self.j_total.setStyleSheet("font-size: 30px;")
        top.addWidget(self.j_total)
        self.j_total_d = sub("")
        top.addWidget(self.j_total_d, 1)
        self.j_sum.v.addLayout(top)
        bb = QHBoxLayout()
        self.j_an = QPushButton(tr("cl.analyze"))
        self.j_an.setObjectName("primary")
        self.j_an.setCursor(Qt.PointingHandCursor)
        self.j_an.clicked.connect(self.analyze)
        self.j_cl = QPushButton(tr("cl.clean_sel"))
        self.j_cl.setObjectName("danger")
        self.j_cl.setCursor(Qt.PointingHandCursor)
        self.j_cl.clicked.connect(self.clean)
        bb.addWidget(self.j_an)
        bb.addWidget(self.j_cl)
        bb.addSpacing(14)
        self.j_sel = []
        for key, fn in (("cl.sel_rec", self.select_default), ("cl.sel_all", lambda: self.select_all(True)),
                        ("cl.sel_none", lambda: self.select_all(False))):
            b = QPushButton(tr(key))
            b.setObjectName("ghost")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            self.j_sel.append((b, key))
            bb.addWidget(b)
        bb.addStretch()
        self.j_sum.v.addLayout(bb)
        self.j_prog = QProgressBar()
        self.j_prog.setFixedHeight(6)
        self.j_prog.setRange(0, 0)
        self.j_prog.setVisible(False)
        self.j_sum.add(self.j_prog)
        self.j_status = AutoLabel()
        self.j_sum.add(self.j_status)
        self.j_last = AutoLabel()
        self.j_sum.add(self.j_last)
        v.addWidget(self.j_sum)
        self.j_rows = {}
        self.j_groups = {}
        for g in CLEAN_GROUPS:
            card = Card(tr("cl.group.%s" % g))
            for item in CLEAN_ITEMS:
                if item["group"] == g:
                    row = CleanRow(item["id"], self.render_junk_total)
                    self.j_rows[item["id"]] = row
                    card.add(row)
            self.j_groups[g] = card
            v.addWidget(card)
        self.deep = Card(tr("cl.deep"))
        self.deep_rows = []
        for key, btn_key, fn in (("dism", "cl.run", self.run_dism), ("hiber", None, None), ("winold", "cl.open_cleanmgr", self.open_cleanmgr),
                                 ("sense", "cl.open_settings", lambda: open_target("ms-settings:storagesense"))):
            r = QFrame()
            r.setObjectName("card2")
            h = QHBoxLayout(r)
            h.setContentsMargins(12, 8, 12, 8)
            col = QVBoxLayout()
            col.setSpacing(2)
            t = QLabel()
            t.setStyleSheet("font-weight: 600;")
            d = sub("")
            col.addWidget(t)
            col.addWidget(d)
            h.addLayout(col, 1)
            if key == "hiber":
                self.hib_sw = ToggleSwitch()
                self.hib_sw.clicked.connect(self.toggle_hibernate)
                h.addWidget(self.hib_sw)
                b = None
            else:
                b = QPushButton(tr(btn_key))
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(fn)
                h.addWidget(b)
            self.deep_rows.append((key, t, d, b, btn_key))
            self.deep.add(r)
        v.addWidget(self.deep)

    def _build_startup(self, v):
        self.s_sum = Card(tr("cl.su_title"))
        self.s_count = self.s_sum.add_text("", "body")
        self.s_d = self.s_sum.add_text(tr("cl.su_d"), "sub")
        bb = QHBoxLayout()
        self.s_dis = QPushButton(tr("cl.su_disable"))
        self.s_dis.setObjectName("primary")
        self.s_dis.clicked.connect(self.disable_flagged)
        self.s_ref = QPushButton(tr("ui.refresh"))
        self.s_ref.clicked.connect(lambda: self.load_startup(force=True))
        self.s_tm = QPushButton(tr("cl.su_taskmgr"))
        self.s_tm.clicked.connect(lambda: subprocess.Popen(["taskmgr.exe", "/0", "/startup"]) if IS_WIN else None)
        for b in (self.s_dis, self.s_ref, self.s_tm):
            b.setCursor(Qt.PointingHandCursor)
            bb.addWidget(b)
        bb.addStretch()
        self.s_sum.v.addLayout(bb)
        v.addWidget(self.s_sum)
        self.s_list = Card(tr("cl.su_list"))
        self.s_box = QVBoxLayout()
        self.s_box.setSpacing(6)
        self.s_list.v.addLayout(self.s_box)
        v.addWidget(self.s_list)

    def _build_programs(self, v):
        self.p_card = Card(tr("cl.pr_title"))
        self.p_d = self.p_card.add_text(tr("cl.pr_d"), "sub")
        tb = QHBoxLayout()
        self.p_filter = QLineEdit()
        self.p_filter.setPlaceholderText(tr("cl.pr_search"))
        self.p_filter.textChanged.connect(lambda _: self.render_programs())
        self.p_flag = QCheckBox(tr("cl.pr_flagged"))
        self.p_flag.toggled.connect(lambda _: self.render_programs())
        self.p_ref = QPushButton(tr("ui.refresh"))
        self.p_ref.clicked.connect(lambda: self.load_programs(force=True))
        self.p_un = QPushButton(tr("cl.pr_uninstall"))
        self.p_un.setObjectName("danger")
        self.p_un.clicked.connect(self.uninstall_selected)
        tb.addWidget(self.p_filter, 1)
        tb.addWidget(self.p_flag)
        tb.addWidget(self.p_ref)
        tb.addWidget(self.p_un)
        self.p_card.v.addLayout(tb)
        self.p_tbl = table(["", "", "", "", ""], stretch=0, min_h=380)
        for i, w in enumerate((0, 200, 90, 100, 130)):
            if w:
                self.p_tbl.setColumnWidth(i, w)
        self.p_tbl.setSortingEnabled(True)
        self.p_card.add(self.p_tbl)
        self.p_status = sub("")
        self.p_card.add(self.p_status)
        v.addWidget(self.p_card)
        self.a_card = Card(tr("cl.appx_title"))
        self.a_d = self.a_card.add_text(tr("cl.appx_d"), "sub")
        self.a_box = QVBoxLayout()
        self.a_box.setSpacing(6)
        self.a_card.v.addLayout(self.a_box)
        v.addWidget(self.a_card)

    def _build_disk(self, v):
        self.d_drives = Card(tr("cl.dk_drives"))
        self.d_drive_box = QVBoxLayout()
        self.d_drive_box.setSpacing(8)
        self.d_drives.v.addLayout(self.d_drive_box)
        v.addWidget(self.d_drives)
        self.d_card = Card(tr("cl.dk_title"))
        self.d_d = self.d_card.add_text(tr("cl.dk_d"), "sub")
        tb = QHBoxLayout()
        self.d_root = QComboBox()
        self.d_root.setMinimumWidth(300)
        self.d_scan = QPushButton(tr("cl.dk_scan"))
        self.d_scan.setObjectName("primary")
        self.d_scan.clicked.connect(lambda: self.scan_disk())
        self.d_stop = QPushButton(tr("bench.stop"))
        self.d_stop.setObjectName("danger")
        self.d_stop.setEnabled(False)
        self.d_stop.clicked.connect(lambda: self._stop.set())
        self.d_up = QPushButton(tr("cl.dk_up"))
        self.d_up.clicked.connect(self.disk_up)
        self.d_show = QPushButton(tr("cl.dk_show"))
        self.d_show.clicked.connect(self.show_selected)
        for w in (self.d_root, self.d_scan, self.d_stop, self.d_up, self.d_show):
            tb.addWidget(w)
        tb.addStretch()
        self.d_card.v.addLayout(tb)
        self.d_status = sub("")
        self.d_card.add(self.d_status)
        self.d_l1 = h2(tr("cl.dk_folders"))
        self.d_card.add(self.d_l1)
        self.d_folders = table(["", "", "", ""], stretch=0, min_h=300)
        for i, w in enumerate((0, 110, 90, 80)):
            if w:
                self.d_folders.setColumnWidth(i, w)
        self.d_folders.setSortingEnabled(True)
        self.d_folders.itemDoubleClicked.connect(self.drill)
        self.d_card.add(self.d_folders)
        self.d_l2 = h2(tr("cl.dk_files"))
        self.d_card.add(self.d_l2)
        self.d_files = table(["", ""], stretch=0, min_h=260)
        self.d_files.setColumnWidth(1, 110)
        self.d_files.setSortingEnabled(True)
        self.d_card.add(self.d_files)
        v.addWidget(self.d_card)

    def _build_services(self, v):
        self.v_card = Card(tr("cl.sv_title"))
        self.v_d = self.v_card.add_text(tr("cl.sv_d"), "sub")
        self.v_box = QVBoxLayout()
        self.v_box.setSpacing(6)
        self.v_card.v.addLayout(self.v_box)
        v.addWidget(self.v_card)

    # ---- text ----------------------------------------------------------------------------------------
    def retranslate(self):
        self.set_header(tr("cl.title"), tr("cl.sub"))
        self.seg.set_labels([tr("cl.tab.%s" % t) for t in self.TABS])
        self.j_sum.title_lbl.setText(tr("cl.summary"))
        self.j_an.setText(tr("cl.analyze"))
        self.j_cl.setText(tr("cl.clean_sel"))
        for b, key in self.j_sel:
            b.setText(tr(key))
        for g, card in self.j_groups.items():
            card.title_lbl.setText(tr("cl.group.%s" % g))
        for row in self.j_rows.values():
            row.retranslate()
        self.deep.title_lbl.setText(tr("cl.deep"))
        for key, t, d, b, btn_key in self.deep_rows:
            t.setText(tr("cl.deep.%s" % key))
            d.setText(tr("cl.deep.%s_d" % key))
            if b is not None:
                b.setText(tr(btn_key))
        self.s_sum.title_lbl.setText(tr("cl.su_title"))
        self.s_d.setText(tr("cl.su_d"))
        self.s_dis.setText(tr("cl.su_disable"))
        self.s_ref.setText(tr("ui.refresh"))
        self.s_tm.setText(tr("cl.su_taskmgr"))
        self.s_list.title_lbl.setText(tr("cl.su_list"))
        self.p_card.title_lbl.setText(tr("cl.pr_title"))
        self.p_d.setText(tr("cl.pr_d"))
        self.p_filter.setPlaceholderText(tr("cl.pr_search"))
        self.p_flag.setText(tr("cl.pr_flagged"))
        self.p_ref.setText(tr("ui.refresh"))
        self.p_un.setText(tr("cl.pr_uninstall"))
        self.p_tbl.setHorizontalHeaderLabels([tr("cl.col.name"), tr("cl.col.pub"), tr("cl.col.size"), tr("cl.col.date"), tr("cl.col.verdict")])
        self.a_card.title_lbl.setText(tr("cl.appx_title"))
        self.a_d.setText(tr("cl.appx_d"))
        self.d_drives.title_lbl.setText(tr("cl.dk_drives"))
        self.d_card.title_lbl.setText(tr("cl.dk_title"))
        self.d_d.setText(tr("cl.dk_d"))
        self.d_scan.setText(tr("cl.dk_scan"))
        self.d_stop.setText(tr("bench.stop"))
        self.d_up.setText(tr("cl.dk_up"))
        self.d_show.setText(tr("cl.dk_show"))
        self.d_l1.setText(tr("cl.dk_folders"))
        self.d_l2.setText(tr("cl.dk_files"))
        self.d_folders.setHorizontalHeaderLabels([tr("cl.col.folder"), tr("cl.col.size"), tr("cl.col.files"), "%"])
        self.d_files.setHorizontalHeaderLabels([tr("cl.col.file"), tr("cl.col.size")])
        self.v_card.title_lbl.setText(tr("cl.sv_title"))
        self.v_d.setText(tr("cl.sv_d"))
        self.render_junk()
        self.render_deep()
        self.render_startup()
        self.render_programs()
        self.render_disk()
        self.render_services()

    def refresh(self):
        self.render_deep()
        if "services" in self._loaded:
            self.render_services()

    def on_show(self):
        self._load_tab(self.seg.index())

    def show_tab(self, i, emit=True):
        for j, w in enumerate(self.panes):
            w.setVisible(j == i)
        if self.seg.index() != i:
            self.seg.set_index(i, emit=False)
        if self.isVisible():
            self._load_tab(i)

    def _load_tab(self, i):
        tab = self.TABS[i]
        if tab == "junk" and not self.analysis and "junk" not in self._loaded and not DEMO:
            self._loaded.add("junk")
            self.analyze()
        elif tab == "startup":
            self.load_startup()
        elif tab == "programs":
            self.load_programs()
        elif tab == "disk":
            self.load_disk()
        elif tab == "services":
            self._loaded.add("services")
            self.render_services()

    def _busy(self):
        return bool(self.worker and self.worker.isRunning())

    def _run(self, fn, done, status_lbl=None, busy_text=None):
        if self._busy():
            self.app.status(tr("op.busy"), error=True)
            return False
        self._stop = threading.Event()
        if status_lbl is not None and busy_text:
            status_lbl.setText(busy_text)
        self.worker = FnWorker(fn)
        if status_lbl is not None:
            self.worker.progress.connect(lambda m: status_lbl.setText(m))
        self.worker.done.connect(done)
        self.worker.failed.connect(lambda e: (self.app.status(e, error=True), status_lbl.setText(e) if status_lbl is not None else None,
                                              self.j_prog.setVisible(False)))
        self.worker.start()
        return True

    # ---- junk ------------------------------------------------------------------------------------------
    def selected(self):
        return [cid for cid, r in self.j_rows.items() if r.cb.isChecked()]

    def select_default(self):
        for cid, r in self.j_rows.items():
            r.cb.setChecked(bool(CLEAN_BY_ID[cid].get("default")))
        self.render_junk_total()

    def select_all(self, on):
        for r in self.j_rows.values():
            r.cb.setChecked(on)
        self.render_junk_total()

    def analyze(self):
        self.j_prog.setVisible(True)

        def done(res):
            self.analysis = res
            self.j_prog.setVisible(False)
            self.j_status.setText(tr("cl.analyzed"))
            self.render_junk()
        self._run(lambda progress: clean_analyze(None, progress, self._stop.is_set), done, self.j_status, tr("cl.analyzing"))

    def clean(self):
        ids = [cid for cid in self.selected() if (self.analysis.get(cid) or {}).get("bytes", 1)]
        if not ids:
            self.app.status(tr("cl.nothing"))
            return
        total = sum((self.analysis.get(cid) or {}).get("bytes", 0) for cid in ids)
        text = tr("cl.confirm", len(ids), fmt_bytes(total) if self.analysis else "?")
        if "recycle" in ids:
            text += "\n\n" + tr("cl.confirm_bin")
        if not confirm(self, text):
            return
        self.j_prog.setVisible(True)

        def done(res):
            self.j_prog.setVisible(False)
            msg = tr("cl.cleaned", fmt_bytes(res.get("freed")), res.get("deleted", 0), res.get("skipped", 0))
            skipped_admin = [cid for cid, r in res.get("items", {}).items() if r.get("admin_skipped")]
            skipped_open = [cid for cid, r in res.get("items", {}).items() if r.get("closed_skipped")]
            if skipped_admin:
                msg += "  " + tr("cl.admin_skipped", len(skipped_admin))
            if skipped_open:
                msg += "  " + tr("cl.closed_skipped", ", ".join(tr("cl.item.%s" % c) for c in skipped_open))
            if DRY_RUN and not DEMO:
                msg += "  " + tr("ui.dry_note")
            self.j_status.setText(msg)
            self.app.status(msg)
            self.analyze()
        self._run(lambda progress: clean_run(ids, progress, self._stop.is_set), done, self.j_status, tr("cl.cleaning"))

    def render_junk_total(self):
        if not self.analysis:
            self.j_total.setText("--")
            self.j_total_d.setText(tr("cl.not_analyzed"))
            return
        sel = self.selected()
        tot = sum((self.analysis.get(c) or {}).get("bytes", 0) for c in sel)
        allb = sum(v.get("bytes", 0) for v in self.analysis.values())
        n = sum(1 for c in sel if (self.analysis.get(c) or {}).get("bytes"))
        self.j_total.setText(fmt_bytes(tot))
        self.j_total_d.setText(tr("cl.total_d", n, fmt_bytes(allb)))

    def render_junk(self):
        for cid, row in self.j_rows.items():
            row.set_result(self.analysis.get(cid))
        self.render_junk_total()
        logs = read_json(CLEAN_LOG_FILE, [])
        freed = sum(l.get("freed", 0) for l in logs if not l.get("dry"))
        self.j_last.setText(tr("cl.last", logs[-1]["when"], fmt_bytes(logs[-1]["freed"]), fmt_bytes(freed)) if logs else "")

    def render_deep(self):
        hib = hibernate_enabled() if (IS_WIN or DEMO) else None
        size = hiberfil_bytes()
        for key, t, d, b, btn_key in self.deep_rows:
            if key == "hiber":
                d.setText(tr("cl.deep.hiber_d") + ("  " + tr("cl.deep.hiber_size", fmt_bytes(size)) if size else ""))
                self.hib_sw.setChecked(bool(hib))
                self.hib_sw.setEnabled(hib is not None)
            if key == "winold":
                old = os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Windows.old")
                exists = IS_WIN and os.path.isdir(old)
                d.setText(tr("cl.deep.winold_d") + ("  " + tr("cl.deep.winold_found") if exists else "  " + tr("cl.deep.winold_none")))

    def run_dism(self):
        if not confirm(self, tr("cl.dism_q")):
            return
        self._run(lambda progress: dism_cleanup(progress), lambda res: (self.j_status.setText(tr("cl.dism_done") if res[0] else res[1]),
                                                                         self.app.status(tr("cl.dism_done") if res[0] else res[1], error=not res[0])),
                  self.j_status, tr("cl.dism_running"))

    def toggle_hibernate(self, on):
        t = TWEAK_BY_ID["hibernate_off"]
        try:
            if on:
                if BACKUP.has(t.id):
                    t.revert()
                else:
                    t._revert({"enabled": True})
            else:
                if not confirm(self, tr("cl.hib_q")):
                    self.render_deep()
                    return
                t.apply()
            self.app.status(tr("ui.dry_note") if DRY_RUN else tr("ui.done"))
        except Exception as e:
            self.app.status(tr("tw.apply_fail", t.name(), e), error=True)
        self.app.states = tweak_states()
        self.render_deep()

    def open_cleanmgr(self):
        if IS_WIN:
            try:
                subprocess.Popen(["cleanmgr.exe", "/d", (os.environ.get("SystemDrive") or "C:")[:2]])
            except OSError as e:
                self.app.status(str(e), error=True)

    # ---- startup ---------------------------------------------------------------------------------------
    def load_startup(self, force=False):
        if "startup" in self._loaded and not force:
            return
        self._loaded.add("startup")

        def done(entries):
            self.entries = entries
            self.render_startup()
        self._run(lambda progress: [dict(e, verdict=startup_verdict(e)) for e in startup_entries()], done)

    def render_startup(self):
        clear_layout(self.s_box)
        entries = self.entries
        on = [e for e in entries if e.get("enabled")]
        flagged = [e for e in on if e.get("verdict") == "off"]
        self.s_count.setText(tr("cl.su_count", len(entries), len(on), len(flagged)) if entries else tr("cl.su_loading"))
        self.s_dis.setEnabled(bool(flagged))
        running = {}
        if psutil and entries and not DEMO:
            for p in iter_procs(["name", "memory_info"]):
                try:
                    running[p.info["name"].lower()] = running.get(p.info["name"].lower(), 0) + p.info["memory_info"].rss
                except Exception:
                    continue
        order = {"off": 0, None: 1, "maybe": 1, "keep": 2}
        for e in sorted(entries, key=lambda x: (order.get(x.get("verdict"), 1), x.get("name", "").lower())):
            row = ToggleItemRow(self.toggle_startup)
            row.data = e
            vk, vc = self.VERDICT_CHIP.get(e.get("verdict"), self.VERDICT_CHIP[None])
            kind = {"run": e.get("hive", ""), "folder": tr("cl.su_folder"), "uwp": tr("cl.su_store")}.get(e.get("kind"), "")
            exe = os.path.basename(e.get("exe") or "").lower()
            mem = running.get(exe)
            if DEMO and e.get("enabled"):
                mem = {"discord": 540, "steam": 210, "spotify": 330, "onedrive": 140}.get(e["name"].lower(), 0) * 1048576
            note = (tr("cl.su_running", mem / 1048576.0) if mem else "")
            row.set(e.get("name"), e.get("command"), e.get("enabled"), [(kind, "dim"), (tr(vk), vc)], note)
            self.s_box.addWidget(row)

    def toggle_startup(self, row, on):
        e = row.data
        f = StartupFix(e["id"], entry={k: e.get(k) for k in ("id", "kind", "name", "command", "exe", "hive", "location", "ahive", "apath",
                                                                "aname", "upath", "state")})
        try:
            if on:
                if BACKUP.has(f.id):
                    f.revert()
                else:
                    if f.needs_admin and not ADMIN and not DRY_RUN:
                        raise PermissionError(tr("ui.admin_req"))
                    startup_set_enabled(f.kw["entry"], True)
            else:
                f.apply()
            e["enabled"] = on
            self.app.status(tr("ui.dry_note") if DRY_RUN and not DEMO else tr("ui.done"))
        except Exception as ex:
            row.sw.setChecked(not on)
            self.app.status(str(ex), error=True)
        self.render_startup()

    def disable_flagged(self):
        flagged = [e for e in self.entries if e.get("enabled") and e.get("verdict") == "off"]
        if not flagged or not confirm(self, tr("cl.su_confirm", len(flagged), ", ".join(e["name"] for e in flagged[:8]))):
            return
        rec = {"key": "startup", "action": {"type": "fixes", "fixes": [{"kind": "su", "target": e["id"], "kw": {"entry": {k: e.get(k) for k in (
            "id", "kind", "name", "command", "exe", "hive", "location", "ahive", "apath", "aname", "upath", "state")}}} for e in flagged]}}

        def done(errs):
            self.app.status("; ".join(errs) if errs else tr("cl.su_done", len(flagged)), error=bool(errs))
            self.load_startup(force=True)
        self._run(lambda progress: apply_fix(rec, progress), done)

    # ---- programs --------------------------------------------------------------------------------------
    def load_programs(self, force=False):
        if "programs" in self._loaded and not force:
            return
        self._loaded.add("programs")
        self.p_status.setText(tr("cl.pr_loading"))

        def done(res):
            self.programs, self.appx = res
            self.p_status.setText("")
            self.render_programs()
        self._run(lambda progress: (installed_programs(), appx_packages()), done)

    def render_programs(self):
        q = self.p_filter.text().strip().lower()
        only = self.p_flag.isChecked()
        rows = [p for p in self.programs if (not q or q in p["name"].lower() or q in (p.get("publisher") or "").lower())
                and (not only or p.get("verdict") in ("off", "maybe"))]
        self.p_tbl.setSortingEnabled(False)
        self.p_tbl.setRowCount(len(rows))
        for i, p in enumerate(rows):
            it = QTableWidgetItem(p["name"])
            it.setData(Qt.UserRole, p["key"])
            self.p_tbl.setItem(i, 0, it)
            self.p_tbl.setItem(i, 1, QTableWidgetItem(p.get("publisher") or ""))
            self.p_tbl.setItem(i, 2, SizeItem(("%.0f MB" % p["size_mb"]) if p.get("size_mb") else "", p.get("size_mb") or 0))
            self.p_tbl.setItem(i, 3, QTableWidgetItem(p.get("installed") or ""))
            vk, vc = self.VERDICT_CHIP.get(p.get("verdict"), self.VERDICT_CHIP[None])
            vi = QTableWidgetItem(tr(vk) if p.get("verdict") else "")
            vi.setForeground(QColor(C.get(vc, C["muted"])))
            self.p_tbl.setItem(i, 4, vi)
        self.p_tbl.setSortingEnabled(True)
        self.p_tbl.sortItems(0, Qt.AscendingOrder)
        if self.programs:
            self.p_status.setText(tr("cl.pr_count", len(self.programs), sum(1 for p in self.programs if p.get("verdict") == "off")))
        clear_layout(self.a_box)
        flagged = [a for a in self.appx if a.get("verdict") in ("off", "maybe") and a.get("removable")]
        if not flagged:
            self.a_box.addWidget(sub(tr("cl.appx_none") if "programs" in self._loaded else ""))
        for a in flagged:
            r = QFrame()
            r.setObjectName("card2")
            h = QHBoxLayout(r)
            h.setContentsMargins(12, 6, 12, 6)
            lab = QLabel(a["nice"])
            lab.setStyleSheet("font-weight: 600;")
            h.addWidget(lab)
            h.addWidget(sub(a["name"]), 1)
            vk, vc = self.VERDICT_CHIP.get(a.get("verdict"), self.VERDICT_CHIP[None])
            h.addWidget(Chip(tr(vk), vc))
            b = QPushButton(tr("cl.remove"))
            b.setObjectName("danger")
            b.clicked.connect(lambda _, pkg=a: self.remove_appx(pkg))
            h.addWidget(b)
            self.a_box.addWidget(r)

    def uninstall_selected(self):
        rows = sorted({i.row() for i in self.p_tbl.selectedIndexes()})
        keys = [self.p_tbl.item(r, 0).data(Qt.UserRole) for r in rows if self.p_tbl.item(r, 0)]
        progs = [p for p in self.programs if p["key"] in keys]
        if not progs:
            self.app.status(tr("cl.pr_pick"))
            return
        if not confirm(self, tr("cl.pr_confirm", ", ".join(p["name"] for p in progs[:5]))):
            return
        msgs = []
        for p in progs:
            ok, msg = uninstall_program(p)
            msgs.append("%s: %s" % (p["name"], tr("cl.pr_started") if ok else msg))
        self.app.status("; ".join(msgs))

    def remove_appx(self, pkg):
        if not confirm(self, tr("cl.appx_confirm", pkg["nice"])):
            return

        def done(res):
            ok, msg = res
            self.app.status(tr("cl.appx_removed", pkg["nice"]) if ok else msg, error=not ok)
            if ok:
                self.appx = [a for a in self.appx if a["full"] != pkg["full"]]
                self.render_programs()
        self._run(lambda progress: remove_appx(pkg), done)

    # ---- disk --------------------------------------------------------------------------------------------
    def load_disk(self):
        if "disk" in self._loaded:
            return
        self._loaded.add("disk")
        self.d_root.clear()
        home = os.path.expanduser("~")
        self.d_root.addItem(tr("cl.dk_home", home), home)
        for d in drives_info():
            self.d_root.addItem(d["mount"], d["mount"])
        self.d_root.addItem(tr("cl.dk_other"), "__pick__")
        self.render_disk()
        if DEMO:
            self.disk = disk_scan(home)
            self.render_disk()

    def render_disk(self):
        clear_layout(self.d_drive_box)
        if "disk" in self._loaded:
            opt = self.app.page_by_name("optimize") if hasattr(self.app, "page_by_name") else None
            rich = {d.get("mount"): d for d in (((opt.scan if opt else None) or {}).get("storage") or {}).get("drives") or []}
            for d in drives_info():
                self.d_drive_box.addWidget(DriveBar(dict(d, **{k: v for k, v in (rich.get(d.get("mount")) or {}).items()
                                                               if k in ("model", "bus", "media", "health")})))
        res = self.disk
        self.d_folders.setSortingEnabled(False)
        self.d_files.setSortingEnabled(False)
        if not res:
            self.d_folders.setRowCount(0)
            self.d_files.setRowCount(0)
            self.d_status.setText(tr("cl.dk_ready"))
        else:
            total = float(res.get("total") or 1)
            kids = res.get("children") or []
            self.d_folders.setRowCount(len(kids))
            for i, (path, size, files) in enumerate(kids):
                it = QTableWidgetItem(path)
                it.setData(Qt.UserRole, path)
                self.d_folders.setItem(i, 0, it)
                self.d_folders.setItem(i, 1, SizeItem(fmt_bytes(size), size))
                self.d_folders.setItem(i, 2, SizeItem(str(files), files))
                self.d_folders.setItem(i, 3, SizeItem("%.1f" % (100.0 * size / total), size))
            big = res.get("largest") or []
            self.d_files.setRowCount(len(big))
            for i, (size, path) in enumerate(big):
                it = QTableWidgetItem(path)
                it.setData(Qt.UserRole, path)
                self.d_files.setItem(i, 0, it)
                self.d_files.setItem(i, 1, SizeItem(fmt_bytes(size), size))
            self.d_status.setText(tr("cl.dk_done", res["root"], fmt_bytes(res.get("total")), res.get("files", 0)) +
                                  ("" if res.get("complete", True) else "  " + tr("cl.dk_partial")))
        self.d_folders.setSortingEnabled(True)
        self.d_files.setSortingEnabled(True)
        self.d_folders.sortItems(1, Qt.DescendingOrder)
        self.d_files.sortItems(1, Qt.DescendingOrder)

    def scan_disk(self, root=None):
        if root is None:
            root = self.d_root.currentData()
            if root == "__pick__":
                root = QFileDialog.getExistingDirectory(self, tr("cl.dk_other"), os.path.expanduser("~"))
                if not root:
                    return
        self.disk_root = root
        self.d_scan.setEnabled(False)
        self.d_stop.setEnabled(True)

        def done(res):
            self.d_scan.setEnabled(True)
            self.d_stop.setEnabled(False)
            self.disk = res
            self.render_disk()
        self._run(lambda progress: disk_scan(root, lambda n, b: progress(tr("cl.dk_progress", n, fmt_bytes(b))), self._stop.is_set),
                  done, self.d_status, tr("cl.dk_scanning", root))

    def drill(self, item):
        path = self.d_folders.item(item.row(), 0).data(Qt.UserRole) if self.d_folders.item(item.row(), 0) else None
        if path and os.path.isdir(path):
            self.scan_disk(path)

    def disk_up(self):
        if self.disk and self.disk.get("root"):
            root = os.path.normpath(self.disk["root"])
            parent = os.path.dirname(root)
            if parent and os.path.normcase(parent) != os.path.normcase(root):
                self.scan_disk(parent)

    def show_selected(self):
        for tbl in (self.d_files, self.d_folders):
            rows = {i.row() for i in tbl.selectedIndexes()}
            if rows:
                it = tbl.item(min(rows), 0)
                if it:
                    show_in_explorer(it.data(Qt.UserRole))
                return

    # ---- services -------------------------------------------------------------------------------------
    def render_services(self):
        clear_layout(self.v_box)
        found = 0
        for name, want in list(SAFE_SERVICES.items()) + list(OPTIONAL_SERVICES.items()):
            i = service_info(name)
            if not i:
                continue
            found += 1
            f = ServiceFix(name, start=want, stop=True)
            row = ToggleItemRow(self.toggle_service)
            row.data = (name, want)
            safe = name in SAFE_SERVICES
            start = i.get("start") or "?"
            if start == "automatic" and i.get("delayed"):
                start = "delayed"
            row.set(i.get("display") or name, "%s  |  %s: %s  |  %s" % (name, tr("cl.sv_start"), tr("cl.sv.%s" % start) if start in SC_START else start,
                                                                          tr("cl.sv.%s" % i.get("status")) if i.get("status") in ("running", "stopped") else i.get("status")),
                    f.is_applied(), [(tr("cl.sv_safe") if safe else tr("cl.sv_optional"), "accent" if safe else "warn")],
                    tr("cl.sv_target", tr("cl.sv.%s" % want)))
            self.v_box.addWidget(row)
        if not found:
            self.v_box.addWidget(sub(tr("cl.sv_none")))

    def toggle_service(self, row, on):
        name, want = row.data
        f = ServiceFix(name, start=want, stop=True)

        def done(err):
            if err:
                self.app.status(err, error=True)
            else:
                self.app.status(tr("ui.dry_note") if DRY_RUN and not DEMO else tr("ui.done"))
            self.render_services()

        def work(progress):
            try:
                if on:
                    f.apply()
                elif BACKUP.has(f.id):
                    f.revert()
                return ""
            except Exception as e:
                return str(e)
        self._run(work, done)

    def shutdown(self):
        self._stop.set()


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
NAV = [("nav.dash", DashboardPage), ("nav.optimize", OptimizePage), ("nav.tweaks", TweaksPage), ("nav.cleaner", CleanerPage),
       ("nav.gpu", GpuPage), ("nav.cpu", CpuPage), ("nav.bench", BenchPage), ("nav.stress", StressPage),
       ("nav.analysis", AnalysisPage), ("nav.presets", PresetsPage), ("nav.export", ExportPage), ("nav.settings", SettingsPage)]
NAV_GLYPH = ["◈", "✦", "⚙", "⌫", "▣", "▤", "▶", "▲", "≋", "★", "⇪", "⋯"]


class TitleBar(QFrame):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setObjectName("titlebar")
        self.setFixedHeight(52)
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 0, 8, 0)
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        h.addWidget(brand)
        self.tag = QLabel(tr("app.tagline"))
        self.tag.setObjectName("tagline")
        h.addWidget(self.tag)
        h.addStretch()
        self.en = QPushButton("EN")
        self.pt = QPushButton("PT")
        for b, code in ((self.en, "en"), (self.pt, "pt")):
            b.setObjectName("lang")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, c=code: win.set_language(c))
            h.addWidget(b)
        h.addSpacing(10)
        mn = QPushButton("_")
        mn.setObjectName("win")
        mn.clicked.connect(win.showMinimized)
        mx = QPushButton("▢")
        mx.setObjectName("win")
        mx.clicked.connect(self.toggle_max)
        cl = QPushButton("✕")
        cl.setObjectName("win")
        cl.clicked.connect(win.close)
        for b in (mn, mx, cl):
            b.setCursor(Qt.PointingHandCursor)
            h.addWidget(b)
        self.sync()

    def sync(self):
        self.en.setChecked(LANG["code"] == "en")
        self.pt.setChecked(LANG["code"] == "pt")
        self.tag.setText(tr("app.tagline"))

    def toggle_max(self):
        if self.win.isMaximized():
            self.win.showNormal()
        else:
            self.win.showMaximized()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            wh = self.win.windowHandle()
            if wh is not None:
                try:
                    wh.startSystemMove()
                except Exception:
                    pass

    def mouseDoubleClickEvent(self, e):
        self.toggle_max()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 820)
        self.settings = read_json(SETTINGS_FILE, {})
        LANG["code"] = self.settings.get("lang", "en")
        self.hw = read_json(HW_FILE, {}) if not DEMO else demo_hardware()
        self.states = tweak_states()
        self.pages = []
        self.monitor = None
        self.mode_worker = None
        self._hw_worker = None
        self._build()
        if self.settings.get("timer_res_on"):
            TIMER.set(True)
            self.states = tweak_states()
            self.refresh_all()
        self.start_monitor()
        self.scan_hardware()

    # ---- layout -----------------------------------------------------------
    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.titlebar = TitleBar(self)
        v.addWidget(self.titlebar)
        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(0)
        self.rail = QFrame()
        self.rail.setObjectName("rail")
        self.rail.setFixedWidth(196)
        rv = QVBoxLayout(self.rail)
        rv.setContentsMargins(0, 12, 0, 12)
        rv.setSpacing(2)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_btns = []
        self.stack = QStackedWidget()
        for i, (key, cls) in enumerate(NAV):
            b = QPushButton("%s   %s" % (NAV_GLYPH[i], tr(key).replace("&", "&&")))
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, idx=i: self.goto(idx))
            self.nav_group.addButton(b, i)
            rv.addWidget(b)
            self.nav_btns.append(b)
            page = cls(self)
            self.pages.append(page)
            self.stack.addWidget(page)
        rv.addStretch()
        ver = QLabel("v%s  %s" % (APP_VERSION, QT_BACKEND))
        ver.setObjectName("sub")
        ver.setAlignment(Qt.AlignCenter)
        rv.addWidget(ver)
        mid.addWidget(self.rail)
        mid.addWidget(self.stack, 1)
        v.addLayout(mid, 1)
        self.statusbar = QFrame()
        self.statusbar.setObjectName("statusbar")
        self.statusbar.setFixedHeight(34)
        sh = QHBoxLayout(self.statusbar)
        sh.setContentsMargins(14, 0, 4, 0)
        sh.setSpacing(6)
        self.status_chips_box = QHBoxLayout()
        self.status_chips_box.setSpacing(6)
        sh.addLayout(self.status_chips_box)
        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("sub")
        sh.addWidget(self.status_lbl, 1)
        sh.addWidget(QSizeGrip(self.statusbar), 0, Qt.AlignBottom | Qt.AlignRight)
        v.addWidget(self.statusbar)
        self.nav_btns[0].setChecked(True)
        self.refresh_status_chips()

    def goto(self, idx):
        self.stack.setCurrentIndex(idx)
        self.nav_btns[idx].setChecked(True)
        page = self.pages[idx]
        if isinstance(page, TweaksPage):
            page.refresh_bg()
        elif isinstance(page, GpuPage):
            page.refresh()
        if hasattr(page, "on_show"):
            page.on_show()

    PAGE_CLASS = {"dash": "DashboardPage", "optimize": "OptimizePage", "tweaks": "TweaksPage", "cleaner": "CleanerPage",
                  "gpu": "GpuPage", "cpu": "CpuPage", "bench": "BenchPage", "stress": "StressPage", "analysis": "AnalysisPage",
                  "presets": "PresetsPage", "export": "ExportPage", "settings": "SettingsPage"}

    def page_by_name(self, name):
        cls = self.PAGE_CLASS.get(name)
        for p in self.pages:
            if type(p).__name__ == cls:
                return p
        return None

    def goto_page(self, name, tab=None):
        p = self.page_by_name(name)
        if p is None:
            return
        self.goto(self.pages.index(p))
        if tab is not None and hasattr(p, "show_tab"):
            p.show_tab(int(tab))

    # ---- state helpers ----------------------------------------------------
    def xmp_state(self):
        sp, rt = self.hw.get("ram_speed"), self.hw.get("ram_rated")
        if not sp or not rt:
            return None
        return sp >= rt - 100

    def xmp_text(self):
        x = self.xmp_state()
        return tr("dash.xmp_unk") if x is None else (tr("dash.xmp_on") if x else tr("dash.xmp_off"))

    def status_chips(self):
        chips = [(tr("st.admin"), "accent") if ADMIN else (tr("st.noadmin"), "danger")]
        if DEMO:
            chips.append((tr("st.demo"), "warn"))
        elif DRY_RUN:
            chips.append((tr("st.dry"), "warn"))
        if self.hw.get("laptop"):
            chips.append((tr("st.laptop"), "cyan"))
        if TIMER.active:
            chips.append((tr("st.timer_on"), "accent"))
        ac = self.hw.get("anticheat") or []
        chips.append((tr("st.anticheat", ", ".join(ac)), "cyan") if ac else (tr("st.anticheat_none"), "dim"))
        if not numpy_available():
            chips.append((tr("st.nonumpy"), "warn"))
        return chips

    def refresh_status_chips(self):
        clear_layout(self.status_chips_box)
        for text, col in self.status_chips():
            self.status_chips_box.addWidget(Chip(text, col))

    def status(self, msg, error=False):
        self.status_lbl.setText(msg)
        self.status_lbl.setStyleSheet("color: %s;" % (C["danger"] if error else C["muted"]))
        if error:
            log("UI error: %s" % msg)

    def refresh_all(self):
        self.states = tweak_states()
        for p in self.pages:
            try:
                p.refresh()
            except Exception as e:
                log("refresh %s: %r" % (type(p).__name__, e))
        self.refresh_status_chips()

    # ---- actions ----------------------------------------------------------
    def toggle_tweak(self, tweak, on):
        try:
            if on:
                tweak.apply()
            else:
                tweak.revert()
            self.status(tr("ui.dry_note") if DRY_RUN else tr("ui.done"))
        except Exception as e:
            self.status(tr("tw.apply_fail", tweak.name(), e), error=True)
        self.refresh_all()

    def apply_builtin(self, mid):
        m = next(x for x in BUILTIN_MODES if x["id"] == mid)
        self.apply_mode_async(m)

    def apply_mode_async(self, mode):
        if self.mode_worker and self.mode_worker.isRunning():
            return
        title = mode_title(mode)
        self.status(tr("pre.applying", title))
        self.mode_worker = FnWorker(lambda progress: apply_mode(mode, progress))
        self.mode_worker.progress.connect(lambda n: self.status(tr("pre.applying", n)))
        self.mode_worker.done.connect(lambda res: self._mode_done(title, mode, res))
        self.mode_worker.failed.connect(lambda e: (self.status(e, error=True), self.refresh_all()))
        self.mode_worker.start()

    def _mode_done(self, title, mode, res):
        on, off, errors = res
        msg = tr("pre.applied", title, on, off)
        if any(TWEAK_BY_ID[t].reboot for t in mode.get("tweaks", []) if t in TWEAK_BY_ID):
            msg += "  " + tr("pre.reboot_note")
        if errors:
            msg += "  |  " + "; ".join(errors)
        self.status(msg, error=bool(errors))
        self.refresh_all()

    def set_language(self, code):
        if code == LANG["code"]:
            self.titlebar.sync()
            return
        LANG["code"] = code
        st = read_json(SETTINGS_FILE, {})
        st["lang"] = code
        write_json(SETTINGS_FILE, st)
        self.titlebar.sync()
        for i, (key, _) in enumerate(NAV):
            self.nav_btns[i].setText("%s   %s" % (NAV_GLYPH[i], tr(key).replace("&", "&&")))
        for p in self.pages:
            p.retranslate()
        self.refresh_status_chips()

    def set_monitor_interval(self, v):
        st = read_json(SETTINGS_FILE, {})
        st["monitor_interval"] = int(v)
        write_json(SETTINGS_FILE, st)
        self.start_monitor()

    # ---- background work --------------------------------------------------
    def start_monitor(self):
        if self.monitor:
            self.monitor.stop()
            self.monitor.wait(2000)
        self.monitor = MonitorWorker(float(read_json(SETTINGS_FILE, {}).get("monitor_interval", 1)))
        self.monitor.sample.connect(self.on_sample)
        self.monitor.start()

    def on_sample(self, s):
        self.pages[0].on_sample(s)

    def scan_hardware(self):
        if DEMO:
            self.hw = demo_hardware()
            self.refresh_all()
            return
        self._hw_worker = FnWorker(lambda progress: detect_hardware())
        self._hw_worker.done.connect(self._hw_done)
        self._hw_worker.failed.connect(lambda e: self.status(e, error=True))
        self._hw_worker.start()

    def _hw_done(self, hw):
        self.hw = hw
        write_json(HW_FILE, hw)
        self.refresh_all()

    def closeEvent(self, e):
        for p in self.pages:
            if hasattr(p, "shutdown"):
                try:
                    p.shutdown()
                except Exception as ex:
                    log("shutdown %s: %r" % (type(p).__name__, ex))
        if self.monitor:
            self.monitor.stop()
            self.monitor.wait(1500)
        super().closeEvent(e)


# ---------------------------------------------------------------------------
# Demo seeding and screenshot mode (for looking at the UI without a Windows box)
# ---------------------------------------------------------------------------
def seed_demo_runs():
    if not load_stress():
        save_stress(demo_stress_record("cpu", 60))
        save_stress(demo_stress_record("combo", 180))
    if RUNS.runs:
        return
    hw = demo_hardware()
    states = {k: False for k in TWEAK_BY_ID}
    r3 = make_run("synthetic", "baseline", hw, states,
                  synth={"cpu_single": 4210.5, "cpu_multi": 61240.0, "mem_gbs": 11.8, "disk_write": 2450.0,
                         "disk_read": 3100.0, "timer_mean": 1.52, "timer_p99": 2.1, "total": 0})
    r3["synth"]["total"] = synthetic_total(r3["synth"])
    RUNS.add(r3)
    r1 = make_run("game", "before tune", hw, states, frametimes=demo_frametimes(60, 262, 0.0012, 1),
                  samples=demo_sensor_track(60, 63, 74))
    RUNS.add(r1)
    st2 = dict(states)
    for k in SAFE_SET:
        st2[k] = True
    r2 = make_run("game", "after SAFE mode", hw, st2, frametimes=demo_frametimes(60, 291, 0.0003, 2),
                  samples=demo_sensor_track(60, 71, 70))
    RUNS.add(r2)


def screenshot_all(win, out_dir):
    """--screenshot DIR [--both-langs] [--full-pages]: one PNG per page (and per CLEANER tab) for looking at the UI."""
    os.makedirs(out_dir, exist_ok=True)
    shots = []
    for i, (key, cls) in enumerate(NAV):
        name = key.split(".")[1]
        shots.append((i, name, None))
        if cls is CleanerPage:
            for t in range(1, len(CleanerPage.TABS)):
                shots.append((i, "%s_%s" % (name, CleanerPage.TABS[t]), t))
    state = {"k": 0}

    def prepare(k):
        i, name, tab = shots[k]
        win.goto(i)
        page = win.pages[i]
        if isinstance(page, AnalysisPage):
            page.vs_combo.setCurrentIndex(2)
            page.chart.hover_x = 400
            page.chart.update()
        if isinstance(page, TweaksPage):
            for tid in ("power_plan", "game_dvr"):
                page.rows[tid].details.setVisible(True)
        if isinstance(page, CleanerPage):
            page.show_tab(tab or 0)
        if isinstance(page, OptimizePage) and page.rows:
            page.rows[0].details.setVisible(True)
        page.verticalScrollBar().setValue(0)

    def step():
        k = state["k"]
        if k > 0:
            i, name, tab = shots[k - 1]
            win.grab().save(os.path.join(out_dir, "%02d_%s_%s.png" % (i, name, LANG["code"])))
            if "--full-pages" in ARGS:
                inner = win.pages[i].widget()
                shot = inner.grab()
                canvas = shot.copy()
                canvas.fill(QColor(C["bg"]))
                cp = QPainter(canvas)
                cp.drawPixmap(0, 0, shot)
                cp.end()
                canvas.save(os.path.join(out_dir, "%02d_%s_%s_full.png" % (i, name, LANG["code"])))
        if k >= len(shots):
            if LANG["code"] == "en" and "--both-langs" in ARGS:
                win.set_language("pt")
                state["k"] = 0
                win.goto(0)
                QTimer.singleShot(900, step)
                return
            QApplication.instance().quit()
            return
        prepare(k)
        state["k"] = k + 1
        QTimer.singleShot(1400, step)

    QTimer.singleShot(1200, step)


def selftest_main():
    """python volt.py --selftest : runs every probe VOLT uses on this machine, read-only except for a short stress
    run (which sets and then restores the GPU preference of python.exe). Prints a table and writes
    volt_data/selftest.json. Exit code 0 when every check returned without an exception."""
    import traceback
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    quick = "--quick" in ARGS
    rep = {"app": "%s %s" % (APP_NAME, APP_VERSION), "when": datetime.now().isoformat(timespec="seconds"), "python": sys.version,
           "exe": sys.executable, "qt": QT_BACKEND, "admin": ADMIN, "demo": DEMO, "dry": DRY_RUN, "numpy": numpy_available(),
           "nvsmi": NVSMI, "checks": []}
    print("VOLT %s selftest  |  python %s  |  %s  |  admin %s  |  numpy %s" % (APP_VERSION, sys.version.split()[0], QT_BACKEND, ADMIN, rep["numpy"]))

    def short(v):
        s = json.dumps(v, ensure_ascii=False, default=str)
        return s if len(s) <= 150 else s[:147] + "..."

    def check(name, fn):
        t0 = time.time()
        try:
            val, ok, err = fn(), True, None
        except Exception:
            val, ok, err = None, False, traceback.format_exc(limit=4)
        ms = int((time.time() - t0) * 1000)
        rep["checks"].append({"name": name, "ok": ok, "ms": ms, "value": val, "error": err})
        print("%-16s %s %7d ms  %s" % (name, "OK " if ok else "ERR", ms, short(val) if ok else (err or "").strip().splitlines()[-1]))

    def pdh_probe():
        q = PdhQuery()
        time.sleep(1.1)
        d = perf_digest(q.collect())
        q.close()
        return {"ok": q.counters and True, "counters": sorted(q.counters), "digest": d}

    def nv_probe():
        s = NvStream(500)
        time.sleep(4.5)
        v = s.read()
        s.stop()
        return {"field": nv_reason_field(), "mode": s.mode, "sample": v}

    check("hardware", detect_hardware)
    check("cim", scan_cim)
    check("pdh", pdh_probe)
    check("displays", display_info)
    check("power_plan", lambda: list(powercfg_active()))
    check("power_mode", power_overlay_get)
    check("power_source", power_source)
    check("uptime", uptime_days)
    check("reboot", reboot_pending)
    check("hibernate", lambda: {"enabled": hibernate_enabled(), "bytes": hiberfil_bytes()})
    check("trim", trim_enabled)
    check("tweaks", tweak_states)
    check("services", lambda: {n: (service_info(n) or {}).get("start") for n in list(SAFE_SERVICES) + list(OPTIONAL_SERVICES)})
    check("startup", lambda: [(e["name"], e["kind"], e["enabled"], startup_verdict(e)) for e in startup_entries()])
    check("programs", lambda: len(installed_programs()))
    check("appx", lambda: [a["name"] for a in appx_packages() if a.get("verdict")])
    check("games", lambda: [(g["name"], g["exe"], gpu_pref_get(g["exe"])) for g in find_games()])
    check("wifi", wifi_info)
    check("ping", lambda: ping_stats(ping("1.1.1.1", 5, 0.1)))
    check("nvidia", nv_probe)
    check("timer", lambda: {"res_ms": timer_resolution_ms(), "sleep1": bench_timer_jitter(60)})
    check("latency", latency_snapshot)
    check("recycle_bin", recycle_bin_info)
    check("drives", drives_info)
    check("junk", lambda: {k: v["bytes"] for k, v in clean_analyze(None).items()})
    if not quick:
        check("stress_cpu", lambda: (lambda r: {"workers": r["workers"], "seen": r["workers_seen"], "exact": r["exact"], "errors": r["errors"],
                                                 "gflops": (r["summary"] or {}).get("gflops_avg"), "mhz": (r["summary"] or {}).get("cpu_eff_mhz_avg"),
                                                 "worker_errors": r["worker_errors"], "threads": r["threads_mode"]})(run_stress("cpu", 8, save=False)))
        check("stress_gpu", lambda: (lambda r: {"info": r["gpu_info"], "fps": (r["summary"] or {}).get("gpu_fps_avg"),
                                                 "util": (r["summary"] or {}).get("gpu_util_avg"), "notes": r["notes"],
                                                 "verdict": r["verdicts"]})(run_stress("gpu", 10, save=False, gpu_size=(800, 450))))
    check("scan", lambda: (lambda s: {"score": s["score"], "fixes": [f["key"] for f in s["fixes"]], "took": s["took_s"]})(
        full_scan({"net": False, "junk": False})))
    path = os.path.join(DATA_DIR, "selftest.json")
    write_json(path, rep)
    bad = [c["name"] for c in rep["checks"] if not c["ok"]]
    print("\n%d checks, %d failed%s. Report: %s" % (len(rep["checks"]), len(bad), (": " + ", ".join(bad)) if bad else "", path))
    return 1 if bad else 0



def main():
    multiprocessing.freeze_support()
    if "--gpu-stress" in sys.argv:
        i = sys.argv.index("--gpu-stress")
        gpu_stress_main(sys.argv[i + 1:i + 4])
        return
    if "--selftest" in sys.argv:
        sys.exit(selftest_main())
    if "--check-deps" in sys.argv:
        import importlib.util
        missing = [m for m in ("psutil", "numpy") if importlib.util.find_spec(m) is None]
        print("missing: " + ", ".join(missing) if missing else "ok (%s)" % QT_BACKEND)
        sys.exit(2 if missing else 0)
    if DEMO:
        seed_demo_runs()
    app = QApplication(sys.argv)
    app.setStyleSheet(qss())
    win = MainWindow()
    win.show()
    shot = None
    for i, a in enumerate(sys.argv):
        if a == "--screenshot" and i + 1 < len(sys.argv):
            shot = sys.argv[i + 1]
    if shot:
        screenshot_all(win, shot)
    run = app.exec if QT_BACKEND == "PySide6" else app.exec_
    sys.exit(run())


if __name__ == "__main__":
    main()
