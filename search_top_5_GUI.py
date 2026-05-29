"""
LIS-SKINS GUI Deal Hunter Client
Особенности: Окна ввода/вывода, кликабельные ссылки, автоматическое сохранение JSON
в папку запуска (включая собранный .exe).
Execution: python search_skin_gui.py
"""

import os
import sys
import json
import requests
import urllib.parse
import webbrowser
import tkinter as tk
from tkinter import ttk, messagebox
from dotenv import load_dotenv

# Загрузка переменных окружения из .env файла
load_dotenv()

TOKEN = os.getenv("LIS_SKINS_API_TOKEN", "")
BASE = "https://api.lis-skins.com/v1"
HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/json",
}


def get_base_path():
    """
    Определяет путь к папке, где запущен скрипт или .exe файл.
    Гарантирует, что JSON сохранится рядом с приложением.
    """
    if getattr(sys, 'frozen', False):
        # Если запущено как скомпилированный .exe
        return os.path.dirname(sys.executable)
    else:
        # Если запущено как обычный .py скрипт
        return os.path.dirname(os.path.abspath(__file__))


def sanitize_filename(name):
    bad_chars = ['★', '|', '/', '\\', ':', '*', '?', '"', '<', '>', ' ']
    clean_name = name
    for char in bad_chars:
        clean_name = clean_name.replace(char, '_')
    while '__' in clean_name:
        clean_name = clean_name.replace('__', '_')
    return clean_name.strip('_').lower()


def generate_seo_clean_link(full_name):
    clean_name = full_name.replace("|", "").replace("(", "").replace(")", "")
    words = [word.strip().lower() for word in clean_name.split(" ") if word.strip()]
    slug = "-".join(words)
    encoded_slug = urllib.parse.quote(slug)
    return f"https://lis-skins.com/market/csgo/{encoded_slug}/"


def evaluate_deals(items):
    evaluated_items = []
    prices = [float(x.get("price", 0)) for x in items if x.get("price")]
    if not prices:
        return items

    min_price, max_price = min(prices), max(prices)
    price_range = max_price - min_price if max_price != min_price else 1

    for item in items:
        try:
            price = float(item.get("price", 0))
            raw_float = item.get("item_float")

            if raw_float is None:
                item["deal_score"] = 0
                evaluated_items.append(item)
                continue

            fl = float(raw_float)

            # --- DEAL SCORE ALGORITHM ---
            if 0.15 <= fl <= 0.38:
                float_factor = 1.0 - ((fl - 0.15) / (0.38 - 0.15))
            elif 0.07 <= fl <= 0.15:
                float_factor = 1.0 - ((fl - 0.07) / (0.15 - 0.07))
            elif 0.38 <= fl <= 0.45:
                float_factor = 1.0 - ((fl - 0.38) / (0.45 - 0.38))
            elif fl < 0.07:
                float_factor = 1.0 - (fl / 0.07)
            else:
                float_factor = 1.0 - ((fl - 0.45) / (1.0 - 0.45))

            price_factor = 1.0 - ((price - min_price) / price_range)
            item["deal_score"] = (price_factor * 0.6) + (float_factor * 0.4)
            evaluated_items.append(item)

        except ValueError:
            item["deal_score"] = 0
            evaluated_items.append(item)

    return evaluated_items


class SkinSearchApp:
    def __init__(self, root):
        self.root = root
        self.root.title("LIS-SKINS Deal Hunter (GUI)")
        self.root.geometry("780x600")
        self.root.minsize(800, 500)

        # Стилизация под темную тему
        style = ttk.Style()
        style.theme_use('clam')

        # Настройка контейнеров
        top_frame = ttk.Frame(root, padding="10")
        top_frame.pack(fill=tk.X)

        ttk.Label(top_frame, text="Exact Skin Name:", font=("Arial", 10, "bold")).pack(side=tk.LEFT, padx=5)

        self.entry_var = tk.StringVar(value="★ Butterfly Knife | Forest DDPAT (Field-Tested)")
        self.entry_skin = ttk.Entry(top_frame, textvariable=self.entry_var, width=50)
        self.entry_skin.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        self.entry_skin.bind("<Return>", lambda event: self.start_search())

        self.btn_search = ttk.Button(top_frame, text="Search", command=self.start_search)
        self.btn_search.pack(side=tk.LEFT, padx=5)

        # Контейнер для ссылок (появится после поиска)
        self.links_frame = ttk.LabelFrame(root, text="🔗 Clickable Links", padding="10")
        self.links_frame.pack(fill=tk.X, padx=10, pady=5)

        self.page_label = ttk.Label(self.links_frame, text="Market Page: (Perform search first)", font=("Arial", 10))
        self.page_label.pack(anchor=tk.W)

        # Поле вывода таблицы результатов
        output_frame = ttk.Frame(root, padding="10")
        output_frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(output_frame, text="💎 TOP 5 BEST VALUE DEALS:", font=("Arial", 10, "bold")).pack(anchor=tk.W, pady=2)

        # Настройка текстового окна с прокруткой для таблицы
        self.txt_output = tk.Text(output_frame, font=("Consolas", 10), wrap=tk.NONE, bd=1, relief=tk.SOLID)
        scrollbar_y = ttk.Scrollbar(output_frame, orient=tk.VERTICAL, command=self.txt_output.yview)
        scrollbar_x = ttk.Scrollbar(output_frame, orient=tk.HORIZONTAL, command=self.txt_output.xview)

        self.txt_output.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

        scrollbar_y.pack(side=tk.RIGHT, fill=tk.Y)
        scrollbar_x.pack(side=tk.BOTTOM, fill=tk.X)
        self.txt_output.pack(fill=tk.BOTH, expand=True)

        # Окно логов/статуса в самом низу
        self.lbl_status = ttk.Label(root, text=" Ready to hunt.", relief=tk.SUNKEN, anchor=tk.W, font=("Arial", 10))
        self.lbl_status.pack(side=tk.BOTTOM, fill=tk.X)

    def open_url(self, url):
        """ Безопасное открытие браузера при клике """
        if url and url.startswith("http"):
            webbrowser.open(url)

    def clear_links_frame(self):
        """ Очищает блок ссылок перед новым поиском """
        for widget in self.links_frame.winfo_children():
            widget.destroy()

    def start_search(self):
        skin_input = self.entry_var.get().strip()
        if not skin_input:
            messagebox.showwarning("Warning", "Please enter a skin name.")
            return

        self.lbl_status.config(text=f" 🔍 Searching for '{skin_input}'...")
        self.btn_search.config(state=tk.DISABLED)
        self.root.update_idletasks()

        params = {
            "game": "csgo",
            "names[]": [skin_input]
        }

        try:
            r = requests.get(f"{BASE}/market/search", headers=HEADERS, params=params, timeout=15)

            self.txt_output.delete("1.0", tk.END)
            self.clear_links_frame()

            if r.status_code == 200:
                data = r.json()
                items = data.get("data", [])

                if not items:
                    self.txt_output.insert(tk.END, "❌ No listings found for this query on the market right now.")
                    self.lbl_status.config(text=" ❌ No listings found.")
                    self.btn_search.config(state=tk.NORMAL)
                    return

                items_with_scores = evaluate_deals(items)
                items_by_deal = sorted(items_with_scores, key=lambda x: x.get("deal_score", 0), reverse=True)

                # Строим чистую таблицу в текстовое поле
                table_header = f"  {'#':<4} {'Price':<12} {'Float':<10} {'Trade Lock':<18} {'Rating'}\n"
                divider = f"  {'-' * 65}\n"

                self.txt_output.insert(tk.END, table_header)
                self.txt_output.insert(tk.END, divider)

                main_page_link = generate_seo_clean_link(skin_input)

                # Добавление главной кликабельной ссылки на страницу товара
                lbl_page = tk.Label(self.links_frame, text=f"🛒 Item Page: {main_page_link}", fg="blue", cursor="hand2",
                                    anchor="w")
                lbl_page.pack(fill=tk.X, anchor=tk.W)
                lbl_page.bind("<Button-1>", lambda e, url=main_page_link: self.open_url(url))

                for i, item in enumerate(items_by_deal[:5], 1):
                    price = f"${item.get('price')}"
                    raw_fl = item.get('item_float')
                    fl_str = f"{float(raw_fl):.4f}" if raw_fl else "None"
                    lock = "🔒 Locked" if item.get('unlock_at') else "🟢 Instant"
                    rating = f"{item.get('deal_score', 0) * 100:.1f}% Match"

                    row = f"  [{i}] {price:<12} {fl_str:<10} {lock:<18} {rating}\n"
                    self.txt_output.insert(tk.END, row)

                    # Формируем превью-ссылку для каждого лота из таблицы
                    item_id = item.get('id', '0')
                    raw_slug = "-".join([w.strip().lower() for w in
                                         item.get('name', '').replace("|", "").replace("(", "").replace(")", "").split(
                                             " ") if w.strip()])
                    preview_link = f"https://ss.lis-skins.com/{urllib.parse.quote(raw_slug)}-{item_id}.webp"

                    # Добавляем кликабельный ярлык превью в блок ссылок верхнего фрейма
                    lbl_preview = tk.Label(self.links_frame, text=f"🖼️ Preview [{i}]: {preview_link}", fg="#0066cc",
                                           cursor="hand2", anchor="w")
                    lbl_preview.pack(fill=tk.X, anchor=tk.W)
                    lbl_preview.bind("<Button-1>", lambda e, url=preview_link: self.open_url(url))

                # --- СОХРАНЕНИЕ JSON В ПАПКУ ЗАПУСКА ПРИЛОЖЕНИЯ ---
                base_dir = get_base_path()

                # Создаем папку search_results там, где лежит скрипт или .exe
                output_dir = os.path.join(base_dir, "search_results")
                os.makedirs(output_dir, exist_ok=True)

                base_name = sanitize_filename(skin_input)
                filename = os.path.join(output_dir, f"{base_name}.json")

                with open(filename, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=4)

                self.lbl_status.config(text=f" ✅ Success. Active: {len(items)} | JSON saved directly to: {filename}")

            else:
                self.txt_output.insert(tk.END, f"❌ API Error ({r.status_code}): {r.text}")
                self.lbl_status.config(text=" ❌ API Request Failed.")

        except Exception as e:
            messagebox.showerror("Error", f"Execution error: {e}")
            self.lbl_status.config(text=" 💥 Error encountered.")

        self.btn_search.config(state=tk.NORMAL)


if __name__ == "__main__":
    root = tk.Tk()
    app = SkinSearchApp(root)
    root.mainloop()