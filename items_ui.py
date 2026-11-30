"""Native item configuration page using the application's existing visual style."""
import tkinter as tk
from tkinter import ttk


class ItemsPage:
    def __init__(self, ui, parent):
        from helper_ui import BG, PANEL, DEEP, TEXT, MUTED, GOLD, LINE, FONT
        self.ui, self.h = ui, ui.h
        self.combos = []
        ui.label(parent, '消耗品使用与装备清理', 20, bold=True).pack(anchor='w', pady=(7, 6))
        ui.label(parent, '消耗品：购买后拖给金币目标干员。装备：只清理，不主动购买。未知物品保留。', 10, MUTED).pack(anchor='w', pady=(0, 12))
        controls = tk.Frame(parent, bg=BG)
        controls.pack(fill='x', pady=(0, 10))
        auto = tk.Checkbutton(controls, text='启用自动道具处理', variable=self.h.items_auto, command=self.changed,
                              bg=BG, fg=GOLD, activebackground=BG, activeforeground=TEXT, selectcolor=DEEP,
                              font=(FONT, 10), highlightthickness=0)
        auto.pack(side='left', padx=(0, 12))
        ui.edit_controls.append(auto)
        self.name = tk.StringVar()
        entry = tk.Entry(controls, textvariable=self.name, width=15, bg=DEEP, fg=TEXT, insertbackground=GOLD,
                         disabledbackground=DEEP, disabledforeground=MUTED, relief='flat', font=(FONT, 10))
        entry.pack(side='left', ipady=8, padx=(0, 8))
        ui.edit_controls.append(entry)
        self.kind = tk.StringVar(value='消耗品')
        kind = ttk.Combobox(controls, textvariable=self.kind, values=['消耗品', '装备清理'], width=10,
                            state='readonly', style='App.TCombobox', font=(FONT, 10))
        kind.pack(side='left', padx=(0, 8))
        self.combos.append(kind)
        ui.button(controls, '添加规则', self.add, primary=True, edit=True).pack(side='left')
        tools = tk.Frame(parent, bg=BG)
        tools.pack(fill='x', pady=(0, 12))
        for text, command in [('框选商店名称', lambda: self.capture('shop')), ('框选栏内图标', lambda: self.capture('icon')),
                              ('移出规则', self.remove)]:
            ui.button(tools, text, command, edit=True).pack(side='left', padx=(0, 10))
        ui.label(tools, '点击列表的启用 / 购买列切换', 9, MUTED).pack(side='left')
        content = tk.Frame(parent, bg=BG)
        content.pack(fill='both', expand=True)
        settings_panel = ui.panel(content)
        settings_panel.pack(side='right', fill='y', padx=(14, 0))
        settings_panel.configure(width=330)
        settings_panel.pack_propagate(False)
        scroller = tk.Canvas(settings_panel, bg=PANEL, highlightthickness=0)
        scroll_settings = ttk.Scrollbar(settings_panel, orient='vertical', command=scroller.yview, style='App.Vertical.TScrollbar')
        scroll_settings.pack(side='right', fill='y')
        scroller.configure(yscrollcommand=scroll_settings.set)
        scroller.pack(fill='both', expand=True)
        settings = tk.Frame(scroller, bg=PANEL)
        settings_window = scroller.create_window((0, 0), window=settings, anchor='nw')
        settings.bind('<Configure>', lambda _: scroller.configure(scrollregion=scroller.bbox('all')))
        scroller.bind('<Configure>', lambda event: scroller.itemconfigure(settings_window, width=event.width))
        ui.label(settings, '栏位与销毁', 12, bold=True).pack(anchor='w', padx=14, pady=(12, 8))
        mode = ttk.Combobox(settings, textvariable=self.h.item_destroy_mode,
                            values=['选中后按 X', '拖到右下角'], state='readonly', style='App.TCombobox', font=(FONT, 10))
        mode.pack(fill='x', padx=14, pady=(0, 8))
        mode.bind('<<ComboboxSelected>>', lambda _: self.changed())
        self.combos.append(mode)
        for text, name in [('设置右下角销毁点', 'discard'), ('框选整排道具栏', 'inventory_region'),
                           ('标记栏位中心（Enter完成）', 'inventory_slots')]:
            button = ui.button(settings, text, lambda n=name: self.h.calibrate(n), edit=True)
            button.configure(pady=4, font=(FONT, 10))
            button.pack(fill='x', padx=14, pady=(0, 6))
        self.info = ui.label(settings, size=9, color=MUTED, wraplength=260, justify='left')
        self.info.pack(anchor='w', padx=14, pady=(0, 6))
        clear = ui.button(settings, '清空栏位标记', self.clear_slots, edit=True)
        clear.configure(pady=5, font=(FONT, 9))
        clear.pack(anchor='w', padx=14, pady=(0, 6))
        single = ui.button(settings, '仅处理已登记道具一次', self.h.start_item_task, edit=True)
        single.configure(pady=7, font=(FONT, 10))
        single.pack(fill='x', padx=14, pady=(0, 10))
        table_panel = ui.panel(content)
        table_panel.pack(side='left', fill='both', expand=True)
        self.table = ttk.Treeview(table_panel, height=6, columns=('enabled', 'name', 'kind', 'buy', 'state'),
                                  show='headings', selectmode='browse', style='Targets.Treeview')
        for key, title, width in [('enabled', '启用', 55), ('name', '名称', 140), ('kind', '类型', 80), ('buy', '购买', 55), ('state', '模板状态', 160)]:
            self.table.heading(key, text=title, anchor='w')
            self.table.column(key, width=width, minwidth=45, stretch=key in ('name', 'state'))
        scroll = ttk.Scrollbar(table_panel, orient='vertical', command=self.table.yview, style='App.Vertical.TScrollbar')
        scroll.pack(side='right', fill='y')
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill='both', expand=True)
        self.table.bind('<Button-1>', self.toggle)
        self.refresh()

    def selected(self):
        keys = self.table.selection()
        return next((t for t in self.h.item_library.targets if keys and t.key == keys[0]), None)

    def changed(self):
        if self.h.can_configure():
            self.h.sync_item_settings()
            self.refresh()

    def add(self):
        if not self.h.can_configure():
            return
        try:
            target = self.h.item_library.add(self.name.get(), 'consumable' if self.kind.get() == '消耗品' else 'equipment')
        except (ValueError, OSError) as error:
            self.h.status.set(str(error))
            return
        self.name.set('')
        self.refresh(target.key)
        self.h.status.set('请框选栏内图标；需要购买的消耗品再框选商店名称。')

    def capture(self, role):
        if not self.h.can_configure():
            return
        target = self.selected()
        if target is None:
            self.h.status.set('先选中一条道具规则。')
            return
        if role == 'shop' and target.kind == 'equipment':
            self.h.status.set('装备规则只负责清理，不参与购买。请框选栏内图标。')
            return
        self.h.calibrate('item_'+role, {'key': target.key, 'name': target.name})

    def remove(self):
        if not self.h.can_configure():
            return
        target = self.selected()
        if target:
            self.h.item_library.remove(target.key)
            self.refresh()

    def toggle(self, event):
        column = self.table.identify_column(event.x)
        key = self.table.identify_row(event.y)
        if column not in ('#1', '#4') or not key or not self.h.can_configure():
            return
        target = next(t for t in self.h.item_library.targets if t.key == key)
        if column == '#1':
            target.enabled = not target.enabled
        elif target.kind == 'consumable':
            target.buy_enabled = not target.buy_enabled
        else:
            self.h.status.set('装备类道具不参与商店购买。')
        self.h.item_library.save()
        self.refresh(key)
        return 'break'

    def clear_slots(self):
        if self.h.can_configure():
            self.h.inventory_settings.slots = []
            self.h._coin_observed = {}
            self.h.item_automation.observed = {}
            self.h.save_settings()
            self.refresh()

    def refresh(self, selected=None):
        current = selected or (self.table.selection()[0] if self.table.selection() else None)
        self.table.delete(*self.table.get_children())
        for target in self.h.item_library.targets:
            status = ('名称✓ ' if target.shop_template is not None else '名称— ')+('图标✓' if target.icon_template is not None else '图标—')
            self.table.insert('', 'end', iid=target.key, values=('☑' if target.enabled else '☐', target.name,
                '消耗品' if target.kind == 'consumable' else '装备清理', '☑' if target.kind == 'consumable' and target.buy_enabled else '—', status))
        if current and self.table.exists(current):
            self.table.selection_set(current)
        settings = self.h.inventory_settings
        self.info.configure(text=f'栏位标记：{len(settings.slots)}处\n销毁点：{settings.discard_point or "未设置（X模式可不设）"}\n局部遮挡装备使用拖拽销毁；完全遮挡需调整站位。')
