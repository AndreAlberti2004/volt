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
APP_VERSION = "1.1.0"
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
    if IS_WIN:
        try:
            ctypes.windll.user32.MessageBoxW(0, _msg, "VOLT", 0x10)
        except Exception:
            pass
    sys.exit(1)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "volt_data")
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
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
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


TWEAKS = [PowerPlanTweak(), CpuMinStateTweak(), UsbSuspendTweak(), PcieAspmTweak(),
          GameDvrTweak(), GameModeTweak(), FseTweak(), HagsTweak(),
          MouseAccelTweak(),
          TimerResTweak(), TimerGlobalTweak(),
          MmSchedulerTweak(), NagleTweak(), TcpTuningTweak(),
          VisualFxTweak()]
TWEAK_BY_ID = {t.id: t for t in TWEAKS}
CATEGORIES = ["power", "game", "input", "timer", "net", "visual"]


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
    QCheckBox { spacing: 8px; }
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

        clear_layout(self.recs_box)
        recs = recommendations(run, hw, states)
        if not recs:
            self.recs_box.addWidget(sub(tr("dash.recs_none")))
        for r in recs[:4]:
            self.recs_box.addWidget(RecCard(r))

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


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
NAV = [("nav.dash", DashboardPage), ("nav.tweaks", TweaksPage), ("nav.gpu", GpuPage), ("nav.cpu", CpuPage),
       ("nav.bench", BenchPage), ("nav.analysis", AnalysisPage), ("nav.presets", PresetsPage),
       ("nav.export", ExportPage), ("nav.settings", SettingsPage)]
NAV_GLYPH = ["◈", "⚙", "▣", "▤", "▶", "≋", "★", "⇪", "⋯"]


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
        if self.monitor:
            self.monitor.stop()
            self.monitor.wait(1500)
        super().closeEvent(e)


# ---------------------------------------------------------------------------
# Demo seeding and screenshot mode (for looking at the UI without a Windows box)
# ---------------------------------------------------------------------------
def seed_demo_runs():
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
    os.makedirs(out_dir, exist_ok=True)
    idx = {"i": 0}

    def step():
        i = idx["i"]
        if i > 0:
            prev = i - 1
            key = NAV[prev][0].split(".")[1]
            win.grab().save(os.path.join(out_dir, "%02d_%s_%s.png" % (prev, key, LANG["code"])))
        if i >= len(NAV):
            if LANG["code"] == "en" and "--both-langs" in ARGS:
                win.set_language("pt")
                idx["i"] = 0
                win.goto(0)
                QTimer.singleShot(900, step)
                return
            QApplication.instance().quit()
            return
        win.goto(i)
        if isinstance(win.pages[i], AnalysisPage):
            win.pages[i].vs_combo.setCurrentIndex(2)
            win.pages[i].chart.hover_x = 400
            win.pages[i].chart.update()
        if isinstance(win.pages[i], TweaksPage):
            for k in ("power_plan", "game_dvr"):
                win.pages[i].rows[k].toggle_details()
        idx["i"] = i + 1
        QTimer.singleShot(1400, step)

    QTimer.singleShot(1200, step)


def main():
    multiprocessing.freeze_support()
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
