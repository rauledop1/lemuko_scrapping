# Script para hacer scraping de lugares y reseñas en Google Maps
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import time
import pandas as pd
import numpy as np
from geopy.geocoders import Nominatim

city = "Puebla"

def get_city_bounds(city_name, delta=0.03):
    """
    Resolves city name to coordinates and returns a bounding box.
    Delta approx 0.06 deg is roughly 6-7km radius, good for a city view.
    """
    try:
        geolocator = Nominatim(user_agent="lemuko_scraper")
        location = geolocator.geocode(city_name)
        if location:
            print(f"Resolved '{city_name}' to: {location.address} ({location.latitude}, {location.longitude})")
            lat, lng = location.latitude, location.longitude
            return lat - delta, lat + delta, lng - delta, lng + delta
        else:
            print(f"Could not resolve city: {city_name}")
            return None
    except Exception as e:
        print(f"Geocoding error: {e}")
        return None

def generate_grid(lat_min, lat_max, lng_min, lng_max, grid_size=3):
    """
    Generates a list of center coordinates for a grid.
    """
    lat_step = (lat_max - lat_min) / grid_size
    lng_step = (lng_max - lng_min) / grid_size
    
    grid_points = []
    for i in range(grid_size):
        for j in range(grid_size):
            center_lat = lat_min + (i * lat_step) + (lat_step / 2)
            center_lng = lng_min + (j * lng_step) + (lng_step / 2)
            grid_points.append((center_lat, center_lng))
            
    return grid_points

def run_grid_scraper():
    # --- CONFIGURATION ---
    CITY_NAME = city
    SEARCH_QUERIES = ["locales comerciales", "locales en renta", "traspaso de negocios", "plazas comerciales"] 
    GRID_SIZE = 3
    # ---------------------

    print("Setting up Chrome options...")
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--lang=es") 

    print("Installing ChromeDriver...")
    webdriver_service = Service(ChromeDriverManager().install())
    
    print("Initializing Driver...")
    driver = webdriver.Chrome(service=webdriver_service, options=chrome_options)
    
    unique_links = set()
    all_businesses = []
    all_reviews = []
    
    try:
        # --- PHASE 0: COORDINATES & RADIUS ---
        CENTER_LAT, CENTER_LNG = 19.003779, -98.243938
        RADIUS_M = 1000
        # 1000m is approx 0.009 decimal degrees
        LAT_MIN, LAT_MAX = CENTER_LAT - 0.0045, CENTER_LAT + 0.0045
        LNG_MIN, LNG_MAX = CENTER_LNG - 0.0045, CENTER_LNG + 0.0045
            
        # --- PHASE 1: HARVEST LINKS (GRID SEARCH) ---
        # Increased GRID_SIZE for better coverage in small area
        grid_points = generate_grid(LAT_MIN, LAT_MAX, LNG_MIN, LNG_MAX, grid_size=3)
        print(f"Generated {len(grid_points)} grid points for search around ({CENTER_LAT}, {CENTER_LNG}).")
        
        for idx, (lat, lng) in enumerate(grid_points):
            print(f"\n--- Grid Point {idx+1}/{len(grid_points)}: {lat:.4f}, {lng:.4f} ---")
            
            for query in SEARCH_QUERIES:
                print(f"  Searching for: '{query}'")
                # Zoom level 16 is approx 1km wide
                url = f"https://www.google.com/maps/search/{query}/@{lat},{lng},16z"
                
                try:
                    driver.get(url)
                    time.sleep(5)
                    
                    wait = WebDriverWait(driver, 10)
                    feed_selector = "div[role='feed']"
                    
                    try:
                        results_container = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, feed_selector)))
                    except:
                        # Fallback for search results that don't have a feed (direct hit)
                        current_url = driver.current_url
                        if "/maps/place/" in current_url:
                            unique_links.add(current_url)
                            print(f"    Direct hit found: {current_url}")
                        continue
                    
                    # Scroll a bit more to ensure we get results in the radius
                    for _ in range(5):
                        driver.execute_script('arguments[0].scrollTop = arguments[0].scrollHeight', results_container)
                        time.sleep(1.5)
                    
                    # Harvest
                    cards = driver.find_elements(By.CSS_SELECTOR, "a.hfpxzc")
                    found_new = 0
                    for card in cards:
                        href = card.get_attribute("href")
                        if href and href not in unique_links:
                            unique_links.add(href)
                            found_new += 1
                    
                    print(f"    Found {found_new} new links. Total unique: {len(unique_links)}")
                except Exception as e:
                    print(f"    Error searching '{query}': {e}")
        
        links_list = list(unique_links)
        print(f"\nTotal unique businesses found: {len(links_list)}")
        
        # --- PHASE 2: VISITING BUSINESSES ---
        # Limit for testing remove slice in production
        for index, link in enumerate(links_list): 
            print(f"Processing {index + 1}/{len(links_list)}: {link}")
            try:
                driver.get(link)
                time.sleep(3)
                wait = WebDriverWait(driver, 10)
                
                # Details
                name = "Unknown"
                try: name = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "h1"))).text
                except: pass
                
                address = "N/A"; phone = "N/A"
                buttons = driver.find_elements(By.CSS_SELECTOR, "button[data-item-id]")
                for btn in buttons:
                    item_id = btn.get_attribute("data-item-id")
                    if "address" in item_id: address = btn.text
                    elif "phone" in item_id: phone = btn.text.replace("Teléfono: ", "")
                
                # Visits / Popularity
                popularity_score = "N/A"
                try:
                    # Look for popular times bars
                    popularity_bars = driver.find_elements(By.CSS_SELECTOR, "div.g27Y4c")
                    if popularity_bars:
                        # Find the current or "usually" bar
                        # This logic estimates 'visits' based on peak popularity
                        # We'll calculate a simple score based on bar heights
                        scores = []
                        for bar in popularity_bars:
                            aria = bar.get_attribute("aria-label")
                            if aria and "popular" in aria.lower():
                                # e.g. "70% popular a las 12:00."
                                try:
                                    percent = int(aria.split("%")[0].split(" ")[-1])
                                    scores.append(percent)
                                except: pass
                        if scores:
                            # Using average of peaks as a proxy
                            popularity_score = sum(scores) / len(scores)
                except: pass

                all_businesses.append({
                    "Name": name, 
                    "Address": address, 
                    "Phone": phone, 
                    "Link": link,
                    "PopularityScore": popularity_score
                })
                
                # Reviews
                keywords = ["Reviews", "Opiniones", "Revisiones", "Reseñas"]
                reviews_tab = None
                for kw in keywords:
                    try:
                        candles = driver.find_elements(By.XPATH, f"//*[contains(., '{kw}')]")
                        for c in candles:
                            if c.tag_name in ["button", "div", "span"] and len(c.text) < 30:
                                reviews_tab = c; break
                        if reviews_tab: break
                    except: pass
                
                if reviews_tab:
                    try:
                        driver.execute_script("arguments[0].click();", reviews_tab)
                        time.sleep(4)
                        
                        try:
                            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "div.jftiEf")))
                             # Scroll logic
                            for _ in range(2):
                                review_items = driver.find_elements(By.CSS_SELECTOR, "div.jftiEf")
                                if review_items:
                                    driver.execute_script("arguments[0].scrollIntoView(true);", review_items[-1])
                                    time.sleep(1.5)
                                    
                            review_items = driver.find_elements(By.CSS_SELECTOR, "div.jftiEf")
                            for r_item in review_items:
                                try:
                                    r_text = ""
                                    try: r_text = r_item.find_element(By.CSS_SELECTOR, "span.wiI7pd").text
                                    except: pass
                                    r_rating = "N/A"
                                    try: r_rating = r_item.find_element(By.CSS_SELECTOR, "span[role='img']").get_attribute("aria-label")
                                    except: pass
                                    
                                    if r_text or r_rating != "N/A":
                                        all_reviews.append({"Business": name, "Rating": r_rating, "Text": r_text})
                                except: pass
                        except: pass
                    except: pass

            except Exception as e:
                print(f"Error processing link {link}: {e}")
                
        # --- SAVE DATA ---
        if all_businesses:
            pd.DataFrame(all_businesses).to_csv(f"google_maps_businesses_{city}_grid.csv", index=False)
            print("Saved google_maps_businesses_grid.csv")
            
        if all_reviews:
            pd.DataFrame(all_reviews).to_csv(f"google_maps_reviews_{city}.csv", index=False)
            print("Saved google_maps_reviews.csv")

    except Exception as e:
        print(f"Global error: {e}")
    finally:
        driver.quit()

if __name__ == "__main__":
    run_grid_scraper()
