import urllib.request
import json
import sys
import os

# Reconfigure stdout/stderr to use UTF-8 to prevent Windows terminal codec encoding crashes
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')

output_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "new_metrics_verification.txt")

def test_point_data():
    lat, lon, year = 31.6295, -7.9811, 2024 # Marrakech area
    url = f"http://localhost:8000/data/point?lat={lat}&lon={lon}&year={year}"
    
    print(f"Requesting point data: {url}")
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req) as response:
            res = json.loads(response.read().decode("utf-8"))
            print("Response:", json.dumps(res, indent=2))
            
            # Check for all 4 core keys
            expected_keys = ["gwsa", "ndwi", "ndvi", "recharge"]
            missing_keys = [k for k in expected_keys if k not in res]
            
            with open(output_file, "w", encoding="utf-8") as f:
                f.write("New Metrics GEE Point Verification\n")
                f.write("==================================\n\n")
                f.write(f"Point: Lat={lat}, Lon={lon}, Year={year}\n")
                f.write(f"Response: {json.dumps(res, indent=2)}\n\n")
                
                if missing_keys:
                    f.write(f"[FAIL] Missing keys {missing_keys}\n")
                    print(f"[FAIL] Missing keys {missing_keys}")
                else:
                    f.write("[SUCCESS] All 4 core metrics returned successfully.\n")
                    print("[SUCCESS] All 4 core metrics returned successfully.")
                    
            return res
    except Exception as e:
        print(f"[ERROR] API Point Data Error: {e}")
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(f"[ERROR] API Point Data Error: {e}\n")
        return None

if __name__ == "__main__":
    test_point_data()
