import geopandas as gpd
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import pandas as pd
import numpy as np
import random

class NCTractMap:
    def __init__(self, root):
        self.root = root
        self.root.title("North Carolina Census Tracts - Community of Interest Analysis")
        self.root.geometry("1400x900")
        
        # Load NC tract shapefile from public source
        print("Loading North Carolina census tract boundaries...")
        self.gdf = self.load_nc_tracts()
        if self.gdf is None or self.gdf.empty:
            messagebox.showerror("Error", "Failed to load NC tract data.")
            return
        
        self.gdf = self.gdf.to_crs(epsg=32119)  # NAD83 / North Carolina
        self.gdf["geometry"] = self.gdf.geometry.buffer(0)
        
        # Initialize data storage for each tract (key by GEOID)
        self.tract_data = {}
        for geoid in self.gdf['GEOID']:
            self.tract_data[geoid] = {}
        print(len(self.tract_data))

        # Getting "approximate" location
        # (Note: centroid on geographic coords is "approximate", but fine for this use)
        self.gdf["centroid_x"] = self.gdf.geometry.centroid.x
        self.gdf["centroid_y"] = self.gdf.geometry.centroid.y

        for idx, row in self.gdf.iterrows():
            geoid = row["GEOID"]
            self.tract_data[geoid]["x"] = row["centroid_x"]
            self.tract_data[geoid]["y"] = row["centroid_y"]

        print("Computing tract neighbors (adjacency)...")
        self.neighbors = self.build_neighbors()
        # Optionally store neighbors inside tract_data as well
        for geoid, data in self.tract_data.items():
            data["neighbors"] = list(self.neighbors.get(geoid, []))
        
        self.current_column = None
        self.show_edges = tk.BooleanVar(value=True)

        ### DISTRICT STUFF: state needed for districts / animation
        self.num_districts = 14
        self.districts_built = False
        self.district_assignment = {}      # GEOID -> district_id
        self.district_growth_order = []    # list of (GEOID, district_id) in assignment order
        self.district_centroids = {}       # district_id -> (x, y)
        # A palette with at least 14 distinct colors
        self.district_colors = [
            "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728",
            "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
            "#bcbd22", "#17becf", "#aec7e8", "#ffbb78",
            "#98df8a", "#ff9896", "#c5b0d5", "#c49c94"
        ]

        self.setup_gui()
        
    def load_nc_tracts(self):
        """Load NC census tracts from local file or download if not exists"""
        import os
        
        local_shapefile = "nc_tracts.shp"
        
        try:
            if os.path.exists(local_shapefile):
                print(f"Loading from local file: {local_shapefile}")
                gdf = gpd.read_file(local_shapefile)
                return gdf
            else:
                print("Local file not found. Downloading from US Census Bureau...")
                # US tracts file; we filter to NC (STATEFP = '37')
                url = "https://www2.census.gov/geo/tiger/GENZ2020/shp/cb_2020_us_tract_500k.zip"
                gdf = gpd.read_file(url)
                
                nc_tracts = gdf[gdf['STATEFP'] == '37'].copy()
                nc_tracts = nc_tracts.to_crs(epsg=4326)  # WGS84
                
                # Save locally for future use
                nc_tracts.to_file(local_shapefile)
                print(f"Saved NC tracts to {local_shapefile}")
                
                return nc_tracts
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load tract data: {str(e)}")
            return None
    
    def setup_gui(self):
        """Create the GUI layout"""

        # === Top control panel (buttons, dropdown, etc.) ===
        control_frame = ttk.Frame(self.root, padding="10")
        control_frame.pack(side=tk.TOP, fill=tk.X)

        # Load CSV button
        ttk.Button(
            control_frame,
            text="Load Data",
            command=self.load_data
        ).pack(side=tk.LEFT, padx=5)

        # Column selector
        ttk.Label(control_frame, text="Display Data:").pack(side=tk.LEFT, padx=5)
        self.column_var = tk.StringVar()
        self.column_combo = ttk.Combobox(
            control_frame,
            textvariable=self.column_var,
            state="readonly",
            width=30
        )
        self.column_combo.pack(side=tk.LEFT, padx=5)
        self.column_combo.bind("<<ComboboxSelected>>", self.update_map)

        # Edge toggle checkbox
        edge_check = ttk.Checkbutton(
            control_frame,
            text="Show Edges",
            variable=self.show_edges,
            command=self.update_map
        )
        edge_check.pack(side=tk.LEFT, padx=15)

        # Export button
        ttk.Button(
            control_frame,
            text="Export Data",
            command=self.export_data
        ).pack(side=tk.LEFT, padx=5)

        # Optional: button to rebuild districts manually
        ttk.Button(
            control_frame,
            text=f"Build {self.num_districts} Districts",
            command=self.build_districts_and_update_ui
        ).pack(side=tk.LEFT, padx=10)

        # === Info panel (status text) ===
        info_frame = ttk.Frame(self.root, padding="10")
        info_frame.pack(side=tk.TOP, fill=tk.X)
        self.info_label = ttk.Label(
            info_frame,
            text="North Carolina Tract Data Viewer"
        )
        self.info_label.pack(side=tk.LEFT)

        # === Main content frame (map on left, district summary on right) ===
        content_frame = ttk.Frame(self.root)
        content_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # --- Sidebar for district populations ---
        self.sidebar_frame = ttk.Frame(content_frame, width=250)
        self.sidebar_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=5, pady=5)

        ttk.Label(
            self.sidebar_frame,
            text="District summary (~4,000 per tract)",
            font=("TkDefaultFont", 10, "bold")
        ).pack(anchor="w", pady=(0, 5))

        # Treeview: District | # tracts | ~ population
        self.district_tree = ttk.Treeview(
            self.sidebar_frame,
            columns=("district", "tracts", "pop"),
            show="headings",
            height=20
        )
        self.district_tree.heading("district", text="District")
        self.district_tree.heading("tracts", text="# tracts")
        self.district_tree.heading("pop", text="~ population")

        self.district_tree.column("district", width=70, anchor="center")
        self.district_tree.column("tracts", width=70, anchor="center")
        self.district_tree.column("pop", width=120, anchor="center")

        self.district_tree.pack(fill=tk.BOTH, expand=True)

        # --- Map canvas on the left ---
        self.fig, self.ax = plt.subplots(figsize=(14, 10))
        self.canvas = FigureCanvasTkAgg(self.fig, master=content_frame)
        self.canvas.get_tk_widget().pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # === Build districts and draw everything by default ===
        self.build_districts_and_update_ui()



    def build_neighbors(self):
        """
        Build a dict mapping each GEOID to a set of neighboring GEOIDs.
        Two tracts are considered neighbors if their geometries share a boundary.
        Uses spatial join with 'intersects' for robustness.
        """
        print("Building exact tract neighbors using spatial join...")
        
        # Work on a copy with a clean index and buffer(0) already applied in __init__
        gdf = self.gdf.reset_index(drop=True).copy()
        gdf["GEOID"] = gdf["GEOID"].astype(str)
        
        # Spatial join: find all pairs that intersect (shares boundary or overlaps)
        # We'll filter out full overlaps below
        joined = gpd.sjoin(
            gdf[["GEOID", "geometry"]],
            gdf[["GEOID", "geometry"]],
            how="inner",
            predicate="intersects",
            lsuffix="left",
            rsuffix="right"
        )

        neighbors = {geoid: set() for geoid in gdf["GEOID"]}
        geom_lookup = {row["GEOID"]: row["geometry"] for _, row in gdf.iterrows()}

        # Go through joined pairs and populate an undirected adjacency
        for _, row in joined.iterrows():
            geoid_left = row["GEOID_left"]
            geoid_right = row["GEOID_right"]
            
            # Skip self-matches
            if geoid_left == geoid_right:
                continue
            
            # Check that they share a boundary (not just a point)
            # Two polygons are neighbors if their intersection is a line (dimension 1)
            geom_left = geom_lookup[geoid_left]
            geom_right = geom_lookup[geoid_right]
            intersection = geom_left.intersection(geom_right)
            
            # If intersection has dimension >= 1 (line or polygon), they're neighbors
            # We want shared boundaries, not just corner points (dimension 0)
            if not intersection.is_empty and intersection.length > 0:
                neighbors[geoid_left].add(geoid_right)
                neighbors[geoid_right].add(geoid_left)

        # Report statistics
        neighbor_counts = [len(v) for v in neighbors.values()]
        print(f"Finished building neighbors. Avg neighbors per tract: {np.mean(neighbor_counts):.1f}")
        print(f"Min neighbors: {min(neighbor_counts)}, Max neighbors: {max(neighbor_counts)}")
        
        return neighbors


    ### DISTRICT STUFF: k-means++ style seeding on tract centroids
    def _select_seed_indices_kmeanspp(self, coords, k):
        """
        Simple k-means++ style seeding without sklearn.
        coords: (N, 2) array
        returns: list of k indices
        """
        n = coords.shape[0]
        if k >= n:
            return list(range(n))

        rng = np.random.default_rng()
        seeds = []

        # Pick first seed randomly
        first_idx = rng.integers(0, n)
        seeds.append(first_idx)

        # Pick remaining seeds
        dists_sq = np.full(n, np.inf)
        for _ in range(1, k):
            # Update dists_sq: distance to nearest seed
            for i in range(n):
                # distance squared to nearest seed
                for s in seeds:
                    dx = coords[i, 0] - coords[s, 0]
                    dy = coords[i, 1] - coords[s, 1]
                    dist2 = dx * dx + dy * dy
                    if dist2 < dists_sq[i]:
                        dists_sq[i] = dist2

            # Probability proportional to distance^2
            probs = dists_sq / dists_sq.sum()
            next_idx = rng.choice(n, p=probs)
            seeds.append(int(next_idx))

        return seeds

    ### DISTRICT STUFF: main builder
    def build_districts(self, k=None, max_attempts=500):
        """
        Build k districts by growing from k seed tracts
        until every tract is assigned.

        - Uses a multi-source BFS style growth.
        - Tries to keep districts balanced with target sizes.
        - Guarantees contiguity by only assigning a tract
        to a district that touches it (including fallback).
        - Automatically re-rolls seeds if the smallest district
        is less than 10% of the ideal size (n / k).
        """
        if k is None:
            k = self.num_districts

        coords = self.gdf[["centroid_x", "centroid_y"]].to_numpy()
        geoids = self.gdf["GEOID"].tolist()
        n = len(geoids)

        ideal_size = n / k
        min_allowed = 0.75 * ideal_size
        print(f"Total tracts: {n}, districts: {k}, ideal size: {ideal_size:.1f}, min allowed: {min_allowed:.1f}")

        best_assignment = None
        best_sizes = None
        best_min_size = -1
        best_growth_order = None

        for attempt in range(1, max_attempts + 1):
            print(f"\n=== District build attempt {attempt} ===")

            # ----- INITIALIZE SEEDS AND TARGET SIZES -----
            seed_indices = self._select_seed_indices_kmeanspp(coords, k)
            seeds = [geoids[i] for i in seed_indices]
            print("Seed GEOIDs:", seeds)

            base = n // k
            extra = n % k
            target_sizes = [base + 1 if i < extra else base for i in range(k)]
            print("Target sizes:", target_sizes)

            district_assignment = {geoid: None for geoid in geoids}
            district_sizes = [0] * k
            growth_order = []

            frontier = {d: set() for d in range(k)}

            # Seed initialization
            for d, geoid in enumerate(seeds):
                district_assignment[geoid] = d
                district_sizes[d] += 1
                growth_order.append((geoid, d))

            # Initialize frontier from seeds
            for d, geoid in enumerate(seeds):
                for nb in self.neighbors.get(geoid, []):
                    if district_assignment[nb] is None:
                        frontier[d].add(nb)

            unassigned = n - k

            # Helper to rebuild frontier if needed
            def rebuild_frontier_for_district(d):
                new_frontier = set()
                for geoid, assigned_d in district_assignment.items():
                    if assigned_d == d:
                        for nb in self.neighbors.get(geoid, []):
                            if district_assignment[nb] is None:
                                new_frontier.add(nb)
                return new_frontier

            # ----- MAIN GROWTH LOOP -----
            while unassigned > 0:
                progress = False

                for d in range(k):
                    # Soft target: deprioritize districts at/above target
                    if district_sizes[d] >= target_sizes[d]:
                        continue

                    # Clean frontier (remove already assigned)
                    frontier[d] = {g for g in frontier[d] if district_assignment[g] is None}
                    if not frontier[d]:
                        frontier[d] = rebuild_frontier_for_district(d)

                    if not frontier[d]:
                        continue

                    candidate = frontier[d].pop()
                    if district_assignment[candidate] is not None:
                        continue

                    district_assignment[candidate] = d
                    district_sizes[d] += 1
                    unassigned -= 1
                    growth_order.append((candidate, d))

                    for nb in self.neighbors.get(candidate, []):
                        if district_assignment[nb] is None:
                            frontier[d].add(nb)

                    progress = True

                    if unassigned <= 0:
                        break

                if not progress:
                    # Neighbor-only fallback, no capacity check
                    print("No growth progress, filling remaining tracts from neighboring districts only.")
                    remaining = [g for g, ass in district_assignment.items() if ass is None]

                    for geoid in remaining:
                        neighbor_ds = [
                            district_assignment[nb]
                            for nb in self.neighbors.get(geoid, [])
                            if district_assignment[nb] is not None
                        ]

                        if not neighbor_ds:
                            print(f"Warning: GEOID {geoid} has no assigned neighbors; leaving for manual handling.")
                            continue

                        counts = {}
                        for nd in neighbor_ds:
                            counts[nd] = counts.get(nd, 0) + 1

                        new_d = max(counts, key=counts.get)

                        district_assignment[geoid] = new_d
                        district_sizes[new_d] += 1
                        growth_order.append((geoid, new_d))
                        unassigned -= 1

                    break  # exit while unassigned > 0

            # ----- CHECK SIZE CRITERION -----
            min_size = min(district_sizes)
            max_size = max(district_sizes)
            print(f"Attempt {attempt}: district sizes = {district_sizes}")
            print(f"Min size: {min_size}, Max size: {max_size}")

            # Track best attempt so far (in case we never hit threshold)
            if min_size > best_min_size:
                best_min_size = min_size
                best_assignment = district_assignment.copy()
                best_sizes = district_sizes[:]
                best_growth_order = growth_order[:]

            if min_size >= min_allowed:
                print(f"Accepted attempt {attempt}: min_size {min_size} >= min_allowed {min_allowed:.1f}")
                final_assignment = district_assignment
                final_sizes = district_sizes
                final_growth_order = growth_order
                break
            else:
                print(f"Rejecting attempt {attempt}: min_size {min_size} < min_allowed {min_allowed:.1f}")
        else:
            # If we never break (no attempt met threshold), use best attempt
            print(f"\nWarning: could not meet min-size threshold after {max_attempts} attempts.")
            print(f"Using best attempt with min_size = {best_min_size}")
            final_assignment = best_assignment
            final_sizes = best_sizes
            final_growth_order = best_growth_order

        # ----- FINALIZE WITH CHOSEN ASSIGNMENT -----
        print("Final district sizes:", final_sizes)
        self.district_sizes = final_sizes

        district_centroids = {}
        for d in range(k):
            members = [g for g, ass in final_assignment.items() if ass == d]
            xs = [self.tract_data[g]["x"] for g in members]
            ys = [self.tract_data[g]["y"] for g in members]
            if xs and ys:
                district_centroids[d] = (float(np.mean(xs)), float(np.mean(ys)))
            else:
                district_centroids[d] = (np.nan, np.nan)

        self.district_assignment = final_assignment
        self.district_growth_order = final_growth_order
        self.district_centroids = district_centroids
        self.districts_built = True

        self.gdf["district_id"] = self.gdf["GEOID"].map(self.district_assignment)
        self.gdf["district_name"] = self.gdf["district_id"].apply(
            lambda d: f"District {int(d) + 1}" if d is not None and not np.isnan(d) else None
        )


    def update_district_pop_list(self):
        """Populate the sidebar table with # tracts and approx population per district."""
        if not self.districts_built:
            return

        # Clear existing rows
        for row in self.district_tree.get_children():
            self.district_tree.delete(row)

        # If we have stored sizes, use them; otherwise compute from assignment
        sizes = {}
        if hasattr(self, "district_sizes") and self.district_sizes:
            for d, size in enumerate(self.district_sizes):
                sizes[d] = size
        else:
            for geoid, d in self.district_assignment.items():
                if d is None:
                    continue
                sizes[d] = sizes.get(d, 0) + 1

        # Insert rows
        for d in range(self.num_districts):
            tracts = sizes.get(d, 0)
            approx_pop = tracts * 4000
            self.district_tree.insert(
                "",
                "end",
                values=(
                    f"{d + 1}",
                    tracts,
                    f"{approx_pop:,}"
                )
            )

    def build_districts_and_update_ui(self):
        self.build_districts(self.num_districts)

        # Update info text
        self.info_label.config(
            text=f"Built {self.num_districts} districts. (All shown)"
        )

        # Draw full district map at once
        self.draw_map()

        # 🔹 Update the district population table
        self.update_district_pop_list()

    def load_data(self):
        """Load a CSV and join to tracts by GEOID (you can adjust this)"""
        filename = filedialog.askopenfilename(
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
        )
        if not filename:
            return
        
        try:
            df = pd.read_csv(filename, dtype={"GEOID": str})
        except Exception as e:
            messagebox.showerror("Error", f"Failed to read CSV: {str(e)}")
            return
        
        if "GEOID" not in df.columns:
            messagebox.showerror("Error", "CSV must contain a 'GEOID' column.")
            return
        
        # Join on GEOID
        self.gdf = self.gdf.merge(df, on="GEOID", how="left")
        
        # Populate the column dropdown with numeric columns (or all, if you want)
        numeric_cols = self.gdf.select_dtypes(include=[np.number]).columns.tolist()
        if numeric_cols:
            self.column_combo['values'] = numeric_cols
            self.info_label.config(text=f"Loaded data columns: {', '.join(numeric_cols)}")
        else:
            self.info_label.config(text="No numeric columns found in data.")
        
        self.draw_map(self.current_column)
    
    def draw_map(self, column=None):
        """Draw the tract map.

        - If a data column is selected -> color by that column.
        - Else if districts have been built -> color by district.
        - Else -> fallback single color.
        """
        self.ax.clear()

        edge_color = 'black' if self.show_edges.get() else 'none'
        edge_width = 0.2 if self.show_edges.get() else 0

        # 1) If a numeric column is selected, show that
        if column and column in self.gdf.columns:
            self.gdf.plot(
                ax=self.ax, column=column, cmap='viridis',
                edgecolor=edge_color, linewidth=edge_width, legend=True,
                legend_kwds={
                    'label': column,
                    'orientation': 'horizontal',
                    'shrink': 0.8,
                    'pad': 0.05
                }
            )
            title = f"North Carolina Tracts — {column}"
        # 2) Otherwise, if we have districts, color by district
        elif "district_id" in self.gdf.columns and self.districts_built:
            colors = []
            for _, row in self.gdf.iterrows():
                d = row["district_id"]
                if d is None or np.isnan(d):
                    colors.append("lightgray")
                else:
                    colors.append(self.district_colors[int(d) % len(self.district_colors)])
            self.gdf.plot(
                ax=self.ax,
                color=colors,
                edgecolor=edge_color,
                linewidth=edge_width
            )

            # draw district centroids & labels
            xs = []
            ys = []
            labels = []
            for d, (cx, cy) in self.district_centroids.items():
                if np.isnan(cx) or np.isnan(cy):
                    continue
                xs.append(cx)
                ys.append(cy)
                labels.append(d + 1)

            if xs:
                # you can uncomment scatter if you want crosses
                # self.ax.scatter(xs, ys, s=40, marker='x')
                for i, label in enumerate(labels):
                    self.ax.text(xs[i], ys[i], str(label),
                                fontsize=10, ha='center', va='center')

            title = "North Carolina Districts"
        # 3) Fallback (should rarely hit)
        else:
            self.gdf.plot(
                ax=self.ax,
                color="lightgray",
                edgecolor=edge_color,
                linewidth=edge_width
            )
            title = "North Carolina Census Tracts"

        self.ax.set_title(title, fontsize=16, fontweight='bold')
        self.ax.axis('off')
        self.canvas.draw()

    
    def update_map(self, event=None):
        """Update map when column selection changes"""
        self.current_column = self.column_var.get()
        if self.current_column == "":
            self.current_column = None
        self.draw_map(self.current_column)

    
    def export_data(self):
        """Export current data to CSV (no geometry)"""
        if self.gdf is None:
            messagebox.showwarning("Warning", "No data to export")
            return
        
        filename = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
        )
        
        if filename:
            try:
                export_df = self.gdf.drop(columns=['geometry'])
                export_df.to_csv(filename, index=False)
                messagebox.showinfo("Success", f"Data exported to {filename}")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to export: {str(e)}")

def main():
    root = tk.Tk()
    app = NCTractMap(root)
    root.mainloop()

if __name__ == "__main__":
    main()
