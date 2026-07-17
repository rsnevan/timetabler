import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Streamlit } from "streamlit-component-lib";

const BORDER = "#2a2d33";
const HEADER_BG = "#1f2227";
const UNFILLED_BG = "#3a2226";
const UNFILLED_TEXT = "#d98d95";
const CLOSED_TEXT = "#5a5f66";

function textColorFor(hex) {
  const r = parseInt(hex.slice(1, 3), 16);
  const g = parseInt(hex.slice(3, 5), 16);
  const b = parseInt(hex.slice(5, 7), 16);
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return luminance > 0.55 ? "#16181c" : "#fafaf9";
}

function TimetableGrid() {
  const [renderData, setRenderData] = useState(null);
  const containerRef = useRef(null);

  useEffect(() => {
    function onRender(event) {
      setRenderData(event.detail);
    }
    Streamlit.events.addEventListener(Streamlit.RENDER_EVENT, onRender);
    Streamlit.setComponentReady();
    return () => Streamlit.events.removeEventListener(Streamlit.RENDER_EVENT, onRender);
  }, []);

  useEffect(() => {
    if (containerRef.current) {
      Streamlit.setFrameHeight(containerRef.current.scrollHeight);
    }
  });

  if (!renderData) return null;
  const { days, stations, slot_labels, cells, employee_colors } = renderData.args;

  return (
    <div
      ref={containerRef}
      style={{
        fontFamily: "system-ui, sans-serif",
        color: "#fafaf9",
        overflowX: "auto",
      }}
    >
      <table style={{ borderCollapse: "collapse", width: "100%", fontSize: "0.85rem" }}>
        <thead>
          <tr>
            <th
              rowSpan={2}
              style={{
                background: HEADER_BG,
                border: `1px solid ${BORDER}`,
                padding: "6px 10px",
                position: "sticky",
                left: 0,
                zIndex: 2,
              }}
            />
            {days.map((day) => (
              <th
                key={day}
                colSpan={stations.length}
                style={{
                  background: HEADER_BG,
                  border: `1px solid ${BORDER}`,
                  padding: "6px 10px",
                  fontWeight: 600,
                }}
              >
                {day}
              </th>
            ))}
          </tr>
          <tr>
            {days.map((day) =>
              stations.map((station) => (
                <th
                  key={day + station}
                  style={{
                    background: HEADER_BG,
                    border: `1px solid ${BORDER}`,
                    padding: "4px 8px",
                    fontFamily: "'JetBrains Mono', ui-monospace, monospace",
                    fontWeight: 500,
                    color: "#90959c",
                  }}
                >
                  {station}
                </th>
              ))
            )}
          </tr>
        </thead>
        <tbody>
          {slot_labels.map((label, slotIdx) => (
            <tr key={slotIdx}>
              <td
                style={{
                  background: HEADER_BG,
                  border: `1px solid ${BORDER}`,
                  padding: "6px 10px",
                  fontFamily: "'JetBrains Mono', ui-monospace, monospace",
                  whiteSpace: "nowrap",
                  position: "sticky",
                  left: 0,
                }}
              >
                {label}
              </td>
              {days.map((day) =>
                stations.map((station) => {
                  const value = cells[`${day}|${slotIdx}|${station}`];
                  let content = "";
                  let bg = "transparent";
                  let color = "#fafaf9";

                  if (value === "-") {
                    content = "·";
                    color = CLOSED_TEXT;
                  } else if (value === null || value === undefined) {
                    content = "open";
                    bg = UNFILLED_BG;
                    color = UNFILLED_TEXT;
                  } else {
                    content = value;
                    bg = employee_colors[value] || "#4a72a0";
                    color = textColorFor(bg);
                  }

                  return (
                    <td
                      key={day + station}
                      style={{
                        border: `1px solid ${BORDER}`,
                        padding: "6px 8px",
                        textAlign: "center",
                        background: bg,
                        color,
                        fontWeight: value && value !== "-" ? 600 : 400,
                        borderRadius: bg !== "transparent" ? 4 : 0,
                      }}
                    >
                      {content}
                    </td>
                  );
                })
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const root = createRoot(document.getElementById("root"));
root.render(<TimetableGrid />);
