# LIS-SKINS Deal Hunter (CS2)

An automated tool for monitoring the LIS-SKINS marketplace. The script queries the platform's official API, identifies active listings for a specified skin, calculates the potential profit margin for each offer based on the price-to-Float Value ratio, and displays the top deals.

The project is available in two versions:
1. **Console Version (`search_top_5.py`)** — A lightweight, interactive script designed to run directly in the terminal. Supports batch searches using a semicolon (`;`) separator.
2. **GUI Version (`search_top_5_GUI.py`)** — A full-fledged desktop application built using the built-in `Tkinter` library (works "out of the box" without requiring the installation of additional UI packages).

## 🚀 Features
- **Smart Profit Assessment (Deal Score):** The algorithm optimizes the search by comparing the lowest market price against the pattern quality (Float Value) for a specific wear category.
- **Direct Links:** Generates valid SEO-friendly links to the item's listing page, as well as instant links to the `.webp` preview images for each listing.
- **Automatic Results Saving:** Every successful scan automatically saves the complete JSON response received from the server to the `search_results/` folder located alongside the application.
- **Portability:** File save paths are configured for compilation; result files will be created in the application's launch directory, even after the script has been compiled into a standalone `.exe` executable.

---

## 🛠️ Setup and Installation

### 1. Cloning and Environment Preparation
Ensure that you have Python version 3.8 or higher installed.

Install the necessary dependencies (standard libraries such as `tkinter` and `json` are already built into Python):
```bash
pip install requests python-dotenv