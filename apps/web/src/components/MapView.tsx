import React, { useEffect, useRef, useState } from "react";
import type { BBox } from "../api/types";

interface MapViewProps {
  bbox?: BBox;
  label?: string;
}

export function MapView({ bbox, label }: MapViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [mapReady, setMapReady] = useState(false);

  useEffect(() => {
    let disposed = false;
    let mapInstance: { remove: () => void } | null = null;

    async function initMap() {
      if (!containerRef.current || !bbox) return;
      try {
        // Lazy-load maplibre-gl so the initial JS bundle stays well below 500 kB gzip
        const maplibregl = await import("maplibre-gl");
        if (disposed || !containerRef.current) return;

        const centerLon = (bbox.west + bbox.east) / 2;
        const centerLat = (bbox.south + bbox.north) / 2;

        const map = new maplibregl.default.Map({
          container: containerRef.current,
          style: {
            version: 8,
            sources: {
              "bbox-source": {
                type: "geojson",
                data: {
                  type: "Feature",
                  properties: { label: label || "Selected AOI" },
                  geometry: {
                    type: "Polygon",
                    coordinates: [
                      [
                        [bbox.west, bbox.south],
                        [bbox.east, bbox.south],
                        [bbox.east, bbox.north],
                        [bbox.west, bbox.north],
                        [bbox.west, bbox.south],
                      ],
                    ],
                  },
                },
              },
            },
            layers: [
              {
                id: "bg",
                type: "background",
                paint: { "background-color": "#0b1220" },
              },
              {
                id: "bbox-fill",
                type: "fill",
                source: "bbox-source",
                paint: { "fill-color": "#38bdf8", "fill-opacity": 0.25 },
              },
              {
                id: "bbox-outline",
                type: "line",
                source: "bbox-source",
                paint: { "line-color": "#38bdf8", "line-width": 2 },
              },
            ],
          },
          center: [centerLon, centerLat],
          zoom: 5,
        });
        mapInstance = map;
        setMapReady(true);
      } catch {
        setMapReady(false);
      }
    }

    void initMap();
    return () => {
      disposed = true;
      mapInstance?.remove();
    };
  }, [bbox, label]);

  if (!bbox) return null;

  return (
    <div className="card">
      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: "0.4rem" }}>
        <strong>Region Preview: {label || "AOI"}</strong>
        <span style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
          [{bbox.west.toFixed(2)}, {bbox.south.toFixed(2)}, {bbox.east.toFixed(2)},{" "}
          {bbox.north.toFixed(2)}] {mapReady ? "· MapLibre" : ""}
        </span>
      </div>
      <div ref={containerRef} className="map-container" aria-label="Bounding box map preview" />
    </div>
  );
}
