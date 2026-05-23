import sys
sys.path.insert(0, "stock_system")
from golden_screener import run_screen
results = run_screen()
print(f"\nDONE: {len(results)} candidates")
