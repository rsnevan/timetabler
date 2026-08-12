import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Streamlit } from "streamlit-component-lib";

const BORDER = "#E1E4EA";
const HEADER_BG = "#F1F3F5";
const INK = "#1B2430";
const UNFILLED_BG = "#FBEEE2";
const UNFILLED_TEXT = "#B5651D";
const UNFILLED_BORDER = "#E8C29B";
const CLOSED_TEXT = "#B7BEC7";
const LABEL_MUTED = "#6B7280";

/** Employee fill (tint) is the color at low alpha over white -- keeps the cell
 * scannable without the block reading as an alarm/terminal highlight. */
function tint(hex, alpha = "1A") {
  return `${hex}${alpha}`;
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
        fontFamily: "'Inter', system-ui, sans-serif",
        color: INK,
        overflowX: "auto",
        border: `1px solid ${BORDER}`,
        borderRadius: "10px",
      }}
    >
      <table style={{ borderCollapse: "collapse", width: "100%", fontSize: "0.83rem" }}>
        <thead>
          <tr>
            <th
              rowSpan={2}
              style={{
                background: HEADER_BG,
                borderBottom: `1px solid ${BORDER}`,
                borderRight: `1px solid ${BORDER}`,
                padding: "8px 12px",
                position: "sticky",
                left: 0,
                zIndex: 2,
                borderTopLeftRadius: "9px",
              }}
            />
            {days.map((day, i) => (
              <th
                key={day}
                colSpan={stations.length}
                style={{
                  background: HEADER_BG,
                  borderBottom: `1px solid ${BORDER}`,
                  borderLeft: i === 0 ? "none" : `1px solid ${BORDER}`,
                  padding: "8px 10px",
                  fontFamily: "'Space Grotesk', 'Inter', sans-serif",
                  fontWeight: 600,
                  fontSize: "0.86rem",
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
                    borderBottom: `1px solid ${BORDER}`,
                    padding: "4px 8px",
                    fontFamily: "'IBM Plex Mono', ui-monospace, monospace",
                    fontWeight: 500,
                    fontSize: "0.75rem",
                    color: LABEL_MUTED,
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
                  borderRight: `1px solid ${BORDER}`,
                  borderBottom: `1px solid ${BORDER}`,
                  padding: "6px 12px",
                  fontFamily: "'IBM Plex Mono', ui-monospace, monospace",
                  fontSize: "0.78rem",
                  color: LABEL_MUTED,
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
                  let color = INK;
                  let borderLeft = "none";
                  let fontWeight = 400;

                  if (value === "-") {
                    content = "·";
                    color = CLOSED_TEXT;
                  } else if (value === null || value === undefined) {
                    content = "open";
                    bg = UNFILLED_BG;
                    color = UNFILLED_TEXT;
                    borderLeft = `2px solid ${UNFILLED_BORDER}`;
                    fontWeight = 500;
                  } else {
                    const employeeColor = employee_colors[value] || "#3D5A80";
                    content = value;
                    bg = tint(employeeColor);
                    color = employeeColor;
                    borderLeft = `2px solid ${employeeColor}`;
                    fontWeight = 600;
                  }

                  return (
                    <td
                      key={day + station}
                      style={{
                        borderBottom: `1px solid ${BORDER}`,
                        borderRight: `1px solid ${BORDER}`,
                        borderLeft,
                        padding: "6px 8px",
                        textAlign: "center",
                        background: bg,
                        color,
                        fontWeight,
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
