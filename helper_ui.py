"""A native, resizable desktop interface. Game actions remain in the controller."""
import time
from dataclasses import replace
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from PIL import Image, ImageTk

from app_paths import APP_NAME, APP_VERSION
from emulator_controller import EmulatorSettings

BG = '#101821'
PANEL = '#18232B'
DEEP = '#121C24'
LINE = '#2A3841'
TEXT = '#E7E9DF'
MUTED = '#93A0A2'
GOLD = '#E7B45A'
GREEN = '#60BFA7'
RED = '#E58A87'
FONT = 'Microsoft YaHei UI'
NUMBER = 'Bahnschrift'


class HelperUI:
    def __init__(self, helper):
        self.h = helper
        self.root = helper.root
        self.root.configure(bg=BG)
        width = min(1180, self.root.winfo_screenwidth()-80)
        height = min(850, self.root.winfo_screenheight()-100)
        self.root.geometry(f'{width}x{height}')
        self.root.minsize(min(1000, width), min(730, height))
        self.edit_controls = []
        self._last_state = None
        self._style()
        self._header()
        self._footer()
        self.tabbar = tk.Frame(self.root, bg=BG)
        self.tabbar.pack(fill='x', padx=28, pady=(0, 14))
        self.notebook = ttk.Notebook(self.root, style='App.TNotebook')
        self.notebook.pack(fill='both', expand=True, padx=28, pady=(0, 18))
        self.dashboard = tk.Frame(self.notebook, bg=BG)
        self.targets_page = tk.Frame(self.notebook, bg=BG)
        self.items_page = tk.Frame(self.notebook, bg=BG)
        self.settings_page = tk.Frame(self.notebook, bg=BG)
        self.notebook.add(self.dashboard, text='运行面板')
        self.notebook.add(self.targets_page, text='目标干员')
        self.notebook.add(self.items_page, text='道具管理')
        self.notebook.add(self.settings_page, text='点位与设置')
        self.navigation = []
        for title, page in [('运行面板', self.dashboard), ('目标干员', self.targets_page), ('道具管理', self.items_page), ('点位与设置', self.settings_page)]:
            slot = tk.Frame(self.tabbar, bg=BG)
            slot.pack(side='left', padx=(0, 28))
            button = tk.Button(slot, text=title, command=lambda p=page: self.notebook.select(p),
                               bg=BG, fg=MUTED, activebackground=BG, activeforeground=TEXT,
                               font=(FONT, 11), relief='flat', bd=0, pady=8, cursor='hand2',
                               highlightthickness=0)
            button.pack()
            rule = tk.Frame(slot, height=2, bg=BG)
            rule.pack(fill='x')
            self.navigation.append((page, button, rule))
        self.notebook.bind('<<NotebookTabChanged>>', self._paint_navigation)
        self._dashboard()
        self._targets()
        from items_ui import ItemsPage
        self.items = ItemsPage(self, self.items_page)
        self._settings()
        self.refresh_targets()
        self._paint_navigation()
        self.append_log('界面预览，不会向游戏发送输入。' if helper.preview else '已就绪。确认目标与点位后，按 F8 开始。')
        self._tick()

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('App.TNotebook', background=BG, borderwidth=0, bordercolor=BG,
                        lightcolor=BG, darkcolor=BG, tabmargins=(0, 0, 0, 0))
        style.configure('App.TNotebook.Tab', background=BG, foreground=MUTED,
                        padding=(22, 12), font=(FONT, 11), borderwidth=0,
                        bordercolor=BG, lightcolor=BG, darkcolor=BG, focuscolor=PANEL)
        style.map('App.TNotebook.Tab', background=[('selected', PANEL)], foreground=[('selected', TEXT)])
        style.layout('App.TNotebook.Tab', [])
        style.configure('Targets.Treeview', background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                        bordercolor=LINE, borderwidth=0, rowheight=38, font=(FONT, 11))
        style.configure('Targets.Treeview.Heading', background=DEEP, foreground=MUTED,
                        font=(FONT, 10), padding=(10, 12), relief='flat')
        style.map('Targets.Treeview', background=[('selected', '#29433D')], foreground=[('selected', TEXT)])
        style.configure('App.Vertical.TScrollbar', background=LINE, troughcolor=PANEL,
                        bordercolor=PANEL, arrowcolor=MUTED)
        style.configure('App.TCombobox', fieldbackground=DEEP, background=LINE, foreground=TEXT,
                        arrowcolor=MUTED, padding=7, bordercolor=LINE)
        style.map('App.TCombobox', fieldbackground=[('readonly', DEEP)], foreground=[('readonly', TEXT)])

    def label(self, parent, text='', size=11, color=TEXT, bold=False, bg=None, **kwargs):
        return tk.Label(parent, text=text, bg=bg or parent.cget('bg'), fg=color,
                        font=(FONT, size, 'bold' if bold else 'normal'), **kwargs)

    def button(self, parent, text, command, primary=False, danger=False, edit=False):
        color = GOLD if primary else PANEL
        foreground = BG if primary else RED if danger else TEXT
        button = tk.Button(parent, text=text, command=command, bg=color, fg=foreground,
                           activebackground='#F0C579' if primary else LINE,
                           activeforeground=BG if primary else TEXT, relief='flat', bd=0,
                           font=(FONT, 11, 'bold' if primary else 'normal'),
                           padx=18, pady=10, cursor='hand2', disabledforeground='#617177',
                           highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD)
        if edit:
            self.edit_controls.append(button)
        return button

    def panel(self, parent):
        return tk.Frame(parent, bg=PANEL, highlightbackground=LINE, highlightthickness=1)

    def _header(self):
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill='x', padx=28, pady=(24, 18))
        mark = tk.Canvas(header, width=58, height=58, bg=BG, highlightthickness=0)
        mark.pack(side='left', padx=(0, 16))
        mark.create_polygon(10, 2, 56, 2, 56, 46, 46, 56, 2, 56, 2, 12,
                            fill=PANEL, outline=GOLD, width=2)
        mark.create_line(2, 12, 15, 12, 15, 2, fill=GOLD, width=2)
        mark.create_text(29, 30, text='卫', fill=GOLD, font=(FONT, 24, 'bold'))
        brand = tk.Frame(header, bg=BG)
        brand.pack(side='left')
        self.label(brand, APP_NAME, 23, bold=True).pack(anchor='w')
        self.label(brand, '多目标识别 / 自动买卖 / 拖拽收取', 10, MUTED).pack(anchor='w', pady=(3, 0))
        right = tk.Frame(header, bg=BG)
        right.pack(side='right')
        self.state_label = self.label(right, '●  待机', 11, GOLD)
        self.state_label.pack(anchor='e')
        self.label(right, f'v{APP_VERSION}   /   MIT', 10, MUTED).pack(anchor='e', pady=(7, 0))

    def _footer(self):
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(side='bottom', fill='x')
        tk.Frame(outer, bg=LINE, height=1).pack(fill='x')
        inner = tk.Frame(outer, bg=BG)
        inner.pack(fill='x', padx=28, pady=16)
        buttons = tk.Frame(inner, bg=BG)
        buttons.pack(side='right', padx=(20, 0))
        self.start_button = self.button(buttons, '开始循环   F8', self.h.toggle, primary=True)
        self.start_button.pack(side='left', padx=(0, 10))
        self.stop_button = self.button(buttons, '停止   F9', self.h.stop, danger=True)
        self.stop_button.pack(side='left')
        message = tk.Frame(inner, bg=BG)
        message.pack(side='left', fill='both', expand=True)
        self.label(message, '游戏保持前台，运行期间保持鼠标空闲。', 10, MUTED).pack(anchor='w')
        self.status_label = self.label(message, size=10, wraplength=620, justify='left')
        self.status_label.configure(textvariable=self.h.status)
        self.status_label.pack(anchor='w', pady=(6, 0))

    def _update_free_guard(self):
        enabled = self.h.free_guard_enabled
        self.free_guard.set(enabled)
        self.mode_label.configure(text='FREE 保护已开启' if enabled else 'FREE 保护已关闭 · 刷新可能消耗金币',
                                  fg=GREEN if enabled else GOLD)

    def _toggle_free_guard(self):
        self.h.apply_free_guard(self.free_guard.get())
        self._update_free_guard()

    def _dashboard(self):
        top = tk.Frame(self.dashboard, bg=BG)
        top.pack(fill='x', pady=(6, 18))
        self.phase_title = self.label(top, '准备开始新的循环', 20, bold=True)
        self.phase_title.pack(side='left')
        self.free_guard = tk.BooleanVar(master=self.root)
        self.mode_label = self.label(top, '', 10, GREEN)
        self._update_free_guard()
        self.mode_label.pack(side='right', anchor='s', pady=5)
        track = tk.Frame(self.dashboard, bg=BG)
        track.pack(fill='x', pady=(0, 18))
        self.steps = {}
        for index, (key, title, subtitle) in enumerate([
                ('refresh', '刷新商店', '刷新后核对卡面'), ('search', '检索目标', '匹配已启用的姓名'),
                ('buy', '买入目标', '逐张处理目标卡片'), ('sell', '选中卖出', '固定位置 / 售出键'),
                ('collect', '拖拽收取', '金币拖到指定干员')]):
            track.columnconfigure(index, weight=1, uniform='stages')
            cell = self.panel(track)
            cell.grid(row=0, column=index, sticky='nsew', padx=(0 if index == 0 else 6, 0))
            number = tk.Label(cell, text=f'{index+1:02}', bg=PANEL, fg=MUTED, font=(NUMBER, 11))
            number.pack(anchor='w', padx=14, pady=(12, 7))
            title_label = self.label(cell, title, 12, bold=True)
            title_label.pack(anchor='w', padx=14)
            self.label(cell, subtitle, 9, MUTED).pack(anchor='w', padx=14, pady=(5, 14))
            self.steps[key] = (cell, number, title_label)
        stats = tk.Frame(self.dashboard, bg=BG)
        stats.pack(fill='x', pady=(0, 18))
        self.stat_labels = {}
        for index, (key, title, unit) in enumerate([
                ('cycles', '已完成轮次', '轮'), ('refreshes', '累计刷新', '次'),
                ('coins', '收取金币图标', '处'), ('balance', '当前金币余额', '金币')]):
            stats.columnconfigure(index, weight=1, uniform='stats')
            card = self.panel(stats)
            card.grid(row=0, column=index, sticky='nsew', padx=(0 if index == 0 else 10, 0))
            self.label(card, title, 10, MUTED).pack(anchor='w', padx=18, pady=(13, 2))
            row = tk.Frame(card, bg=PANEL)
            row.pack(fill='x', padx=18)
            value = tk.Label(row, text='—' if key == 'balance' else '0', font=(NUMBER, 29),
                             bg=PANEL, fg=GOLD if key == 'balance' else TEXT)
            value.pack(side='left')
            self.label(row, unit, 9, MUTED).pack(side='left', anchor='s', padx=(7, 0), pady=8)
            self.stat_labels[key] = value
            if key == 'balance':
                self.balance_delta = self.label(card, '本次变化 —', 9, MUTED)
                self.balance_delta.pack(anchor='w', padx=18, pady=(0, 12))
            else:
                self.label(card, '本次运行', 9, MUTED).pack(anchor='w', padx=18, pady=(0, 12))
        lower = tk.Frame(self.dashboard, bg=BG)
        lower.pack(fill='both', expand=True)
        lower.columnconfigure(0, weight=3)
        lower.columnconfigure(1, weight=2)
        lower.rowconfigure(0, weight=1)
        log_panel = self.panel(lower)
        log_panel.grid(row=0, column=0, sticky='nsew', padx=(0, 14))
        self.label(log_panel, '运行记录', 12, bold=True).pack(anchor='w', padx=18, pady=(14, 8))
        self.log = tk.Text(log_panel, bg=DEEP, fg=TEXT, font=(FONT, 10), relief='flat',
                           highlightthickness=0, padx=12, pady=10, wrap='word', height=6,
                           spacing1=3, spacing3=5, state='disabled')
        self.log.pack(fill='both', expand=True, padx=12, pady=(0, 12))
        self.log.tag_configure('time', foreground=MUTED)
        self.log.tag_configure('notice', foreground=GOLD)
        summary = self.panel(lower)
        summary.grid(row=0, column=1, sticky='nsew')
        row = tk.Frame(summary, bg=PANEL)
        row.pack(fill='x', padx=18, pady=(14, 10))
        self.label(row, '本轮检索名单', 12, bold=True).pack(side='left')
        self.manage_button = self.button(row, '管理目标', lambda: self.notebook.select(self.targets_page))
        self.manage_button.configure(font=(FONT, 9), pady=4, padx=10)
        self.manage_button.pack(side='right')
        self.target_summary = self.label(summary, size=13, wraplength=330, justify='left', color=GOLD)
        self.target_summary.pack(anchor='w', padx=18, pady=(0, 12))
        self.funds_policy_label = self.label(summary, self.h.purchase_policy.caption, 10, GOLD,
                                             wraplength=330, justify='left')
        self.funds_policy_label.pack(anchor='w', padx=18, pady=(0, 12))
        self.balance_seen = self.label(summary, '余额尚未读取', 9, MUTED)
        self.balance_seen.pack(anchor='w', padx=18, pady=(0, 8))
        self.button(summary, '只读一次金币余额', self.h.start_balance_task, edit=True).pack(anchor='w', padx=18, pady=(0, 16))

    def _targets(self):
        self.label(self.targets_page, '选择要自动买卖的干员', 20, bold=True).pack(anchor='w', pady=(7, 7))
        self.label(self.targets_page, '不限定干员名单。填写名称并框选姓名，点击启用列可同时勾选多个目标。',
                   10, MUTED).pack(anchor='w', pady=(0, 18))
        controls = tk.Frame(self.targets_page, bg=BG)
        controls.pack(fill='x', pady=(0, 14))
        entry = tk.Entry(controls, textvariable=self.h.new_target_name, bg=DEEP, fg=TEXT,
                         insertbackground=GOLD, relief='flat', font=(FONT, 11),
                         disabledbackground=DEEP, disabledforeground=MUTED,
                         highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD, width=18)
        entry.pack(side='left', ipady=10, padx=(0, 10))
        entry.bind('<Return>', lambda _event: self.h.add_operator())
        self.edit_controls.append(entry)
        self.button(controls, '添加并框选', self.h.add_operator, primary=True, edit=True).pack(side='left', padx=(0, 10))
        self.button(controls, '重新框选', self.h.replace_operator, edit=True).pack(side='left', padx=(0, 10))
        self.button(controls, '移出列表', self.h.remove_operator, danger=True, edit=True).pack(side='left')
        recovery = tk.Frame(self.targets_page, bg=BG)
        recovery.pack(fill='x', pady=(0, 12))
        self.button(recovery, '设为补金币目标', self.h.choose_recovery_target, edit=True).pack(side='left', padx=(0, 8))
        self.button(recovery, '清除', lambda: self.h.choose_recovery_target(clear=True), edit=True).pack(side='left', padx=(0, 12))
        self.recovery_label = self.label(recovery, '', 10, GOLD)
        self.recovery_label.pack(side='left')
        content = tk.Frame(self.targets_page, bg=BG)
        content.pack(fill='both', expand=True)
        preview = self.panel(content)
        preview.pack(side='right', fill='y', padx=(16, 0))
        preview.configure(width=270)
        preview.pack_propagate(False)
        self.label(preview, '姓名模板', 12, bold=True).pack(anchor='w', padx=18, pady=18)
        self.preview_name = self.label(preview, '选择一条记录', 13, GOLD)
        self.preview_name.pack(anchor='w', padx=18, pady=(0, 12))
        self.preview_image = self.label(preview, '这里显示框选的姓名图像', 10, MUTED)
        self.preview_image.pack(anchor='center', padx=18, pady=18)
        self.label(preview, '框住卡片底部的完整姓名。\n可带上方一小行文字，避开头像、指针和动画边框。\n\n例如将诗怀雅与姓名上方文字一并框选。',
                   10, MUTED, justify='left', wraplength=225).pack(anchor='w', padx=18, pady=18)
        table_panel = self.panel(content)
        table_panel.pack(side='left', fill='both', expand=True)
        self.table = ttk.Treeview(table_panel, columns=('enabled', 'name', 'state'), show='headings',
                                  selectmode='browse', style='Targets.Treeview')
        for key, label, width in [('enabled', '启用', 70), ('name', '目标名称', 230), ('state', '模板状态', 120)]:
            self.table.heading(key, text=label, anchor='w')
            self.table.column(key, width=width, minwidth=60, anchor='w', stretch=key == 'name')
        scroll = ttk.Scrollbar(table_panel, orient='vertical', command=self.table.yview, style='App.Vertical.TScrollbar')
        scroll.pack(side='right', fill='y')
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill='both', expand=True)
        self.h.target_table = self.table
        self.table.bind('<Button-1>', self.h.on_target_click)
        self.table.bind('<<TreeviewSelect>>', self._preview_target)

    def _settings(self):
        canvas = tk.Canvas(self.settings_page, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(self.settings_page, orient='vertical', command=canvas.yview, style='App.Vertical.TScrollbar')
        scroll.pack(side='right', fill='y')
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(fill='both', expand=True)
        page = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=page, anchor='nw')
        page.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(window, width=event.width))
        self.label(page, '点位与运行设置', 20, bold=True).pack(anchor='w', pady=(7, 16))
        columns = tk.Frame(page, bg=BG)
        columns.pack(fill='both', expand=True)
        columns.columnconfigure(0, weight=1, uniform='settings')
        columns.columnconfigure(1, weight=1, uniform='settings')
        left = self.panel(columns)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        right = self.panel(columns)
        right.grid(row=0, column=1, sticky='nsew')
        self.label(left, '识别模板与操作位置', 13, bold=True).pack(anchor='w', padx=18, pady=(16, 12))
        guard = tk.Checkbutton(left, text='启用 FREE 保护（仅免费时刷新）',
            variable=self.free_guard, command=self._toggle_free_guard, bg=PANEL, fg=TEXT,
            activebackground=PANEL, activeforeground=TEXT, selectcolor=DEEP, font=(FONT, 10), highlightthickness=0)
        guard.pack(anchor='w', padx=16)
        self.edit_controls.append(guard)
        self.label(left, '关闭后不检查 FREE，循环刷新、重试和单次测试都可能消耗金币。', 9, GOLD,
                   wraplength=410, justify='left').pack(anchor='w', padx=18, pady=(3, 6))
        for name, label in [('free', 'FREE 状态（检测用）'), ('coin', '地面金币模板'), ('money', '右下角金币余额区域')]:
            row = tk.Frame(left, bg=PANEL)
            row.pack(fill='x', padx=18, pady=7)
            self.label(row, label, 10).pack(side='left')
            self.button(row, '重新框选', lambda n=name: self.h.calibrate(n), edit=True).pack(side='right')
        self.button(left, '检测本地截图', self.h.test_screenshot_file, edit=True).pack(anchor='w', padx=18, pady=(8, 5))
        for variable, name in [(self.h.sell_position, 'sell'), (self.h.coin_position, 'coin_target')]:
            row = tk.Frame(left, bg=PANEL)
            row.pack(fill='x', padx=18, pady=7)
            text = self.label(row, size=10, wraplength=280, justify='left')
            text.configure(textvariable=variable)
            text.pack(side='left')
            self.button(row, '设置', lambda n=name: self.h.calibrate(n), edit=True).pack(side='right')
        self.label(left, '点位按游戏客户区比例换算，移动窗口后仍可使用。', 9, MUTED,
                   wraplength=440, justify='left').pack(anchor='w', padx=18, pady=(10, 18))
        self.label(right, '运行方式', 13, bold=True).pack(anchor='w', padx=18, pady=(16, 12))
        for label, variable in [('连续循环', self.h.continuous), ('买入后自动选中并卖出', self.h.auto_sell),
                                ('卖出后自动拖拽收金币', self.h.auto_collect)]:
            control = tk.Checkbutton(right, text=label, variable=variable, bg=PANEL, fg=TEXT,
                                     activebackground=PANEL, activeforeground=TEXT, selectcolor=DEEP,
                                     font=(FONT, 10), anchor='w', padx=0, pady=7, highlightthickness=0)
            control.pack(anchor='w', padx=18)
            self.edit_controls.append(control)
        coin_recovery = tk.Checkbutton(right, text='金币确认失败时跳过本轮剩余金币',
            variable=self.h.continue_on_coin_uncertainty, command=self.h.apply_coin_uncertainty,
            bg=PANEL, fg=TEXT, activebackground=PANEL, activeforeground=TEXT,
            selectcolor=DEEP, font=(FONT, 10), anchor='w', pady=7, highlightthickness=0)
        coin_recovery.pack(anchor='w', padx=18)
        self.edit_controls.append(coin_recovery)
        entries = tk.Frame(right, bg=PANEL)
        entries.pack(fill='x', padx=18, pady=12)
        for col, (label, variable) in enumerate([('刷新等待 / 秒', self.h.delay), ('干员识别阈值', self.h.threshold), ('刷新总上限', self.h.limit)]):
            entries.columnconfigure(col, weight=1)
            self.label(entries, label, 9, MUTED).grid(row=0, column=col, sticky='w', pady=(0, 7))
            field = tk.Entry(entries, textvariable=variable, bg=DEEP, fg=TEXT, insertbackground=GOLD,
                             disabledbackground=DEEP, disabledforeground=MUTED,
                             relief='flat', font=(FONT, 11), width=10)
            field.grid(row=1, column=col, sticky='ew', padx=(0, 10), ipady=8)
            self.edit_controls.append(field)
        for col, (label, variable) in enumerate([('资金触发下限', self.h.funds_low), ('恢复购买上限', self.h.funds_resume)]):
            self.label(entries, label+' / 0～99', 9, MUTED).grid(row=2, column=col, sticky='w', pady=(12, 7))
            field = tk.Spinbox(entries, from_=0, to=99, textvariable=variable, width=8,
                               bg=DEEP, fg=TEXT, insertbackground=GOLD, buttonbackground=LINE,
                               disabledbackground=DEEP, disabledforeground=MUTED, relief='flat', font=(FONT, 11))
            field.grid(row=3, column=col, sticky='ew', padx=(0, 10), ipady=6)
            self.edit_controls.append(field)
        apply = self.button(entries, '应用资金设置', self.h.apply_funds_settings, edit=True)
        apply.configure(font=(FONT, 9), padx=8, pady=7)
        apply.grid(row=3, column=2, sticky='ew')
        ocr = tk.Checkbutton(entries, text='启用余额OCR与资金保护（关闭可减少识别耗时）',
            variable=self.h.balance_ocr_enabled, command=self.h.apply_balance_ocr, bg=PANEL, fg=TEXT,
            activebackground=PANEL, activeforeground=TEXT, selectcolor=DEEP, font=(FONT, 9), highlightthickness=0)
        ocr.grid(row=12, column=0, columnspan=3, sticky='w', pady=(10, 4))
        self.edit_controls.append(ocr)
        for col, (label, variable, upper) in enumerate([
                ('拖拽时长 / 0.01～5秒', self.h.drag_time, 5),
                ('动作等待倍率 / 0.01～3', self.h.action_multiplier, 3)]):
            self.label(entries, label, 9, MUTED).grid(row=4, column=col, sticky='w', pady=(12, 7))
            field = tk.Spinbox(entries, from_=.01, to=upper, increment=.01, textvariable=variable,
                               bg=DEEP, fg=TEXT, insertbackground=GOLD, buttonbackground=LINE,
                               disabledbackground=DEEP, disabledforeground=MUTED,
                               relief='flat', font=(FONT, 11), width=10)
            field.grid(row=5, column=col, sticky='ew', padx=(0, 10), ipady=6)
            self.edit_controls.append(field)
        speed = self.button(entries, '应用速度设置', self.h.apply_timing_settings, edit=True)
        speed.configure(font=(FONT, 9), padx=8, pady=7)
        speed.grid(row=5, column=2, sticky='ew')
        self.label(entries, '刷新等待最低0.01秒；倍率1为原速，越小越快。\n姓名多帧复核独立计时，截图和游戏响应耗时另计。',
                   9, MUTED, justify='left', wraplength=420).grid(row=6, column=0, columnspan=3, sticky='w', pady=(10, 4))
        preset = self.button(entries, '填入建议速度（10%余量）', self.h.fill_recommended_speed, edit=True)
        preset.configure(font=(FONT, 9), pady=7)
        preset.grid(row=7, column=0, columnspan=3, sticky='ew', pady=(4, 4))
        self.label(entries, '本机一分钟测速', 11, GOLD, bold=True).grid(row=8, column=0, columnspan=3, sticky='w', pady=(16, 6))
        self.calibration_label = self.label(entries, self.h.calibration_caption(), 9, MUTED, justify='left', wraplength=420)
        self.calibration_label.grid(row=9, column=0, columnspan=3, sticky='w', pady=(0, 8))
        self.measure_button = self.button(entries, '统计一分钟', self.h.request_minute_calibration)
        self.measure_button.configure(font=(FONT, 9), pady=7)
        self.measure_button.grid(row=10, column=0, sticky='ew', padx=(0, 10))
        self.button(entries, '填入测速建议', self.h.fill_measured_speed, edit=True).grid(row=10, column=1, columnspan=2, sticky='ew')
        self.label(entries, '满60秒后生成建议并继续循环；暂停后填入，可自行修改。\n完整数据见程序目录 speed_calibration.txt / .json。',
                   9, MUTED, justify='left', wraplength=420).grid(row=11, column=0, columnspan=3, sticky='w', pady=(8, 4))
        self.label(right, '输入方式', 9, MUTED).pack(anchor='w', padx=18, pady=(0, 6))
        combo = ttk.Combobox(right, textvariable=self.h.input_choice, state='readonly', style='App.TCombobox',
                             values=['前台输入（推荐）', '窗口消息（兼容）'], font=(FONT, 10))
        combo.pack(fill='x', padx=18, pady=(0, 16))
        # Combobox needs readonly rather than normal when unlocked.
        self.input_combo = combo
        self.label(right, '刷新上限在本次运行内累计，完成一轮不会清零。', 9, MUTED,
                   wraplength=420, justify='left').pack(anchor='w', padx=18, pady=(0, 16))
        tools = tk.Frame(page, bg=BG)
        tools.pack(fill='x', pady=(16, 0))
        self.button(tools, '仅测试一次刷新', self.h.test_refresh, edit=True).pack(side='left', padx=(0, 12))
        self.button(tools, '仅收金币', self.h.start_coin_task, edit=True).pack(side='left', padx=(0, 12))
        self.label(tools, '点击后 5 秒内切回游戏。', 10, MUTED).pack(side='left')
        emulator = tk.Frame(page, bg=BG)
        emulator.pack(fill='x', pady=(10, 0))
        self.button(emulator, '模拟器连接', self._emulator_settings, edit=True).pack(side='left', padx=(0, 12))
        self.button(emulator, '测试模拟器截图', lambda: self.h.calibrate_emulator('emulator_preview'),
                    edit=True).pack(side='left', padx=(0, 12))
        self.button(emulator, '标记模拟器刷新按钮', lambda: self.h.calibrate_emulator('emulator_refresh'),
                    edit=True).pack(side='left')
        self.emulator_status = self.label(page, '', 9, MUTED, bg=BG)
        self.emulator_status.pack(anchor='w', pady=(8, 8))

    def _emulator_settings(self):
        if not self.h.can_configure():
            return
        previous = self.h.emulator
        window = tk.Toplevel(self.root)
        window.title('模拟器连接')
        window.configure(bg=PANEL, padx=20, pady=16)
        window.transient(self.root)
        window.columnconfigure(0, weight=1)
        enabled = tk.BooleanVar(window, value=previous.enabled)
        adb = tk.StringVar(window, value=previous.adb_path)
        serial = tk.StringVar(window, value=previous.serial)
        title = tk.StringVar(window, value=previous.title)
        sell = tk.StringVar(window, value=previous.sell_key)
        taps = tk.StringVar(window, value=str(previous.buy_taps))
        def choose_adb():
            path = filedialog.askopenfilename(parent=window, title='选择模拟器自带的 adb.exe',
                                              filetypes=[('应用程序', '*.exe')])
            if path:
                adb.set(path)

        def bind_window():
            window.withdraw()
            self.h.status.set('3 秒内切到模拟器窗口，再返回保存连接。')
            def finish():
                if not window.winfo_exists():
                    return
                active_title = self.h.read_foreground_title()
                window.deiconify()
                window.lift()
                if active_title and APP_NAME not in active_title and active_title != '模拟器连接':
                    title.set(active_title)
                else:
                    messagebox.showerror('绑定失败', '请切到要绑定的模拟器窗口，再试一次。', parent=window)
            self.root.after(3000, finish)

        def save():
            if not self.h.can_configure():
                return
            current = EmulatorSettings(enabled.get(), adb.get().strip(), serial.get().strip(),
                                       title.get().strip(), previous.refresh_point, sell.get().strip().upper(), int(taps.get()))
            if (current.title, current.serial) != (previous.title, previous.serial):
                current = replace(current, refresh_point=None)
            try:
                current.validate()
                self.h.emulator = current
                self.h.save_settings()
            except (OSError, ValueError) as error:
                self.h.emulator = previous
                messagebox.showerror('无法保存连接', str(error), parent=window)
                return
            window.destroy()
            self.h.say('已保存模拟器设置。请先测试截图，再标记刷新按钮。' if current.enabled else '已切换到 PC 客户端。')

        tk.Checkbutton(window, text='启用安卓模拟器', variable=enabled, bg=PANEL, fg=TEXT,
                       activebackground=PANEL, activeforeground=TEXT, selectcolor=DEEP,
                       font=(FONT, 11)).grid(row=0, column=0, columnspan=2, sticky='w')
        fields = [('ADB 程序（可留空从 PATH 查找）', adb, '浏览', choose_adb),
                  ('本机 ADB 地址或序列号（仅一台时可留空）', serial, None, None),
                  ('模拟器窗口标题', title, '绑定前台窗口', bind_window),
                  ('售出快捷键（填已在模拟器中测试的键）', sell, None, None)]
        for index, (label, variable, button, action) in enumerate(fields):
            row = index*2+1
            self.label(window, label, 10, MUTED).grid(row=row, column=0, columnspan=2, sticky='w', pady=(8, 3))
            tk.Entry(window, textvariable=variable, width=42, bg=DEEP, fg=TEXT,
                     insertbackground=GOLD, font=(FONT, 10)).grid(row=row+1, column=0, sticky='ew', ipady=4)
            if button:
                self.button(window, button, action).grid(row=row+1, column=1, sticky='ew', padx=(8, 0))
        self.label(window, '购买时点击次数', 10, MUTED).grid(row=9, column=0, sticky='w', pady=(8, 3))
        ttk.Combobox(window, textvariable=taps, values=('1', '2'), state='readonly', width=6).grid(row=10, column=0, sticky='w')
        self.label(window, '先在模拟器开启 ADB。售出键要对应整备区，建议手动试一次。', 9, MUTED,
                   wraplength=420, justify='left').grid(row=11, column=0, columnspan=2, sticky='w', pady=(10, 10))
        self.button(window, '保存连接', save, primary=True).grid(row=12, column=0, sticky='w')
        window.bind('<Escape>', lambda _: window.destroy())

    def refresh_targets(self, selected=None):
        self.table.delete(*self.table.get_children())
        for target in self.h.target_library.targets:
            self.table.insert('', 'end', iid=target.key,
                              values=('☑' if target.enabled else '☐', target.name,
                                      '已记录' if target.template is not None else '需要重新框选'))
        if selected and self.table.exists(selected):
            self.table.selection_set(selected)
        names = [t.name for t in self.h.target_library.enabled()]
        key = self.h.get_purchase_policy().recovery_target_key
        recovery = next((t for t in self.h.target_library.targets if t.key == key), None)
        text = f'补金币目标：{recovery.name}' if recovery else '补金币目标：未选择'
        if recovery and not recovery.enabled:
            text += '（未启用）'
        self.recovery_label.configure(text=text)
        self.target_summary.configure(text='、'.join(names) if names else '还没有启用目标\n前往“目标干员”页添加姓名模板。')
        self._preview_target()

    def _paint_navigation(self, _event=None):
        current = self.notebook.select()
        for page, button, rule in self.navigation:
            active = str(page) == current
            button.configure(fg=GOLD if active else MUTED)
            rule.configure(bg=GOLD if active else BG)

    def _preview_target(self, _event=None):
        selected = self.table.selection()
        if not selected:
            self.preview_name.configure(text='选择一条记录')
            self.preview_image.configure(image='', text='这里显示框选的姓名图像')
            return
        target = next(t for t in self.h.target_library.targets if t.key == selected[0])
        self.preview_name.configure(text=target.name)
        if target.template is None:
            self.preview_image.configure(image='', text='模板缺失，请点击“重新框选”。')
            return
        image = Image.fromarray(target.template).convert('RGB')
        factor = min(3, 225/image.width, 110/image.height)
        image = image.resize((round(image.width*factor), round(image.height*factor)), Image.Resampling.LANCZOS)
        self._preview_image = ImageTk.PhotoImage(image, master=self.root)
        self.preview_image.configure(image=self._preview_image, text='')

    def append_log(self, text):
        self.log.configure(state='normal')
        self.log.insert('end', time.strftime('%H:%M:%S') + '  ', 'time')
        self.log.insert('end', text + '\n', 'notice' if any(s in text for s in ('失败', '未确认', '暂停')) else '')
        if int(self.log.index('end-1c').split('.')[0]) > 250:
            self.log.delete('1.0', '40.0')
        self.log.see('end')
        self.log.configure(state='disabled')

    def _tick(self):
        running = self.h.running.is_set()
        busy = self.h.busy
        preview = self.h.preview
        state = (running, busy, preview)
        if state != self._last_state:
            self._last_state = state
            self.state_label.configure(text='●  界面预览' if preview else '●  运行中' if running else '●  正在停止' if busy else '●  待机',
                                       fg=GREEN if running else GOLD)
            self.start_button.configure(text='暂停运行   F8' if running else '开始循环   F8',
                                         state='disabled' if preview or (busy and not running) else 'normal')
            self.stop_button.configure(state='disabled' if preview else 'normal')
            for control in self.edit_controls:
                control.configure(state='disabled' if busy or preview else 'normal')
            self.input_combo.configure(state='disabled' if busy or preview else 'readonly')
            for combo in self.items.combos:
                combo.configure(state='disabled' if busy or preview else 'readonly')
        phase = self.h.current_phase
        labels = {'idle': '准备开始新的循环', 'starting': '准备启动，请切回游戏', 'refresh': '正在刷新商店',
                  'search': '正在检索目标干员', 'buy': '正在双击买入', 'sell': '正在选中并卖出',
                  'collect': '正在拖拽收取金币', 'waiting': '本轮完成，准备下一轮',
                  'item_buy': '正在购买消耗品', 'item_use': '正在使用消耗品', 'item_destroy': '正在清理装备道具'}
        title = labels.get(phase, '正在运行')
        if running and self.h.current_target_name and phase in ('buy', 'sell', 'item_buy', 'item_use', 'item_destroy'):
            title += '：' + self.h.current_target_name
        self.phase_title.configure(text=title)
        for key, (cell, number, title_label) in self.steps.items():
            active = running and phase == key
            cell.configure(highlightbackground=GOLD if active else LINE)
            number.configure(fg=GOLD if active else MUTED)
            title_label.configure(fg=GOLD if active else TEXT)
        for key in ('cycles', 'refreshes', 'coins'):
            self.stat_labels[key].configure(text=str(self.h.stats.get(key, 0)))
        value = getattr(self.h, 'balance', None)
        initial = getattr(self.h, 'balance_start', None)
        self.stat_labels['balance'].configure(text=str(value) if value is not None else '—')
        self.balance_delta.configure(text=f'本次变化 {value-initial:+d}' if value is not None and initial is not None else '本次变化 —')
        seen = getattr(self.h, 'balance_seen', '')
        error = getattr(self.h, 'balance_error', '')
        caption = ('余额更新于 ' + seen) if seen else '余额尚未读取，可单独测试或随运行更新。'
        if error:
            caption += '\n当前未识别，请检查余额区域。'
        self.balance_seen.configure(text=caption)
        policy = self.h.purchase_policy
        self.funds_policy_label.configure(text=policy.caption, fg=GREEN if policy.mode == 'normal' else GOLD)
        eligible = [t.name for t in self.h.target_library.enabled() if policy.allows(t)]
        self.target_summary.configure(text='、'.join(eligible) if eligible else '当前资金状态下暂无可购买目标')
        self.calibration_label.configure(text=self.h.calibration_caption())
        emulator = self.h.emulator
        state = '已标记刷新按钮' if emulator.refresh_point else '待标记刷新按钮'
        self.emulator_status.configure(text=f'模拟器模式 · {state}' if emulator.enabled else '当前使用 PC 客户端')
        measuring = self.h.minute_calibration.progress()[0] == 'measuring'
        self.measure_button.configure(state='disabled' if preview or measuring else 'normal')
        self.root.after(200, self._tick)
