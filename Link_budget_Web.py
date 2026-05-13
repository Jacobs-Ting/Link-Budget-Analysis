import streamlit as st
import graphviz
import pdfplumber
import urllib.request
import json
import re
import pandas as pd
import math

# ==========================================
# [1] Page Configuration & CSS Injection
# ==========================================
st.set_page_config(page_title="RF End-to-End Link Budget Agent", layout="wide", page_icon="📡")

# 🌟 [V45.1 修復] UI/UX 終極視覺優化 CSS - 鎖死外框與完美卷軸
st.markdown("""
<style>
/* 1. 懸停自動放大魔法 (Hover-Zoom) */
g.node {
    transition: transform 0.25s cubic-bezier(0.175, 0.885, 0.32, 1.275);
    transform-box: fill-box;
    transform-origin: center;
}
g.node:hover {
    transform: scale(1.15);
    cursor: pointer;
}

/* 2. 完美的橫向卷軸：鎖死外框，讓 SVG 在裡面自由滑動 */
div[data-testid="stGraphVizChart"] {
    width: 100% !important;
    max-width: 100% !important; /* 絕對鎖死外框寬度，不准跑出右側邊界 */
    overflow-x: auto !important; /* 內容超過邊界時自動產生底部卷軸 */
    overflow-y: visible !important; /* 允許 hover 放大時方塊稍微凸出上下邊界 */
    padding-bottom: 25px; /* 預留底部卷軸與放大的空間 */
}
div[data-testid="stGraphVizChart"] svg {
    max-width: none !important; /* 解除內部 SVG 圖表的寬度封印，讓它保持原比例 */
    width: auto !important;
    height: auto !important;
}
</style>
""", unsafe_allow_html=True)

# 1. Init Tx Nodes & Parameters
if "tx_nodes" not in st.session_state:
    st.session_state.tx_nodes = [
        {"id": 0, "name": "Tx Transceiver", "gain": -5.0, "limit": 10.0, "type": "source", "limit_mode": "output"},
        {"id": 1, "name": "Pre-Driver", "gain": 12.0, "limit": 15.0, "type": "amp", "limit_mode": "output"},
        {"id": 2, "name": "Power Amp (PA)", "gain": 28.0, "limit": 30.0, "type": "amp", "limit_mode": "output"},
        {"id": 3, "name": "Duplexer", "gain": -2.5, "limit": 33.0, "type": "filter", "limit_mode": "input"}
    ]
if "tx_papr" not in st.session_state: st.session_state.tx_papr = 8.5
if "tx_band" not in st.session_state: st.session_state.tx_band = "n78 (3.5 GHz)"

# 2. Init Rx Nodes & Parameters
if "rx_nodes" not in st.session_state:
    st.session_state.rx_nodes = [
        {"id": 0, "name": "Antenna Port / Trace", "gain": -0.5, "nf": 0.5, "limit": 50.0, "type": "trace"},
        {"id": 1, "name": "SAW Filter (GPS)", "gain": -1.5, "nf": 1.5, "limit": 30.0, "type": "filter"},
        {"id": 2, "name": "LNA", "gain": 18.0, "nf": 0.8, "limit": -5.0, "type": "amp"},
        {"id": 3, "name": "Rx Transceiver", "gain": 0.0, "nf": 4.0, "limit": 0.0, "type": "amp"}
    ]
if "rx_band" not in st.session_state: st.session_state.rx_band = "L1 (1575.42 MHz)"
if "rx_bw" not in st.session_state: st.session_state.rx_bw = 2.0      
if "rx_snr" not in st.session_state: st.session_state.rx_snr = -1.0     
if "rx_temp" not in st.session_state: st.session_state.rx_temp = 25.0   
if "rx_blocker_pin" not in st.session_state: st.session_state.rx_blocker_pin = -20.0 
if "rx_gps_mode" not in st.session_state: st.session_state.rx_gps_mode = False 

# 3. Common Parameters
if "ai_results" not in st.session_state: st.session_state.ai_results = {}
if "plm_db" not in st.session_state: st.session_state.plm_db = pd.DataFrame()

# ==========================================
# [2] Core Engine: Tx Cascaded Calculation
# ==========================================
def calculate_tx_chain():
    papr = st.session_state.tx_papr
    p_avg_in = 0.0
    for i, node in enumerate(st.session_state.tx_nodes):
        node['is_fail'] = False 
        if node['type'] == "source":
            node['p_avg_out'] = node['gain']
            node['p_peak_out'] = node['gain'] + papr
            if node['p_peak_out'] > node['limit']: node['is_fail'] = True
            p_avg_in = node['p_avg_out']
        else:
            node['p_avg_in'] = p_avg_in
            node['p_peak_in'] = p_avg_in + papr
            node['p_avg_out'] = p_avg_in + node['gain']
            node['p_peak_out'] = node['p_avg_out'] + papr
            if node.get('limit_mode', 'output') == 'input':
                if node['p_peak_in'] > node['limit']: node['is_fail'] = True
            else:
                if node['p_peak_out'] > node['limit']: node['is_fail'] = True
            p_avg_in = node['p_avg_out']

# ==========================================
# [3] Core Engine: Rx Cascaded Calculation
# ==========================================
def calculate_rx_chain():
    cum_gain_lin = 1.0
    sys_f_lin = 0.0
    cum_gain_db = 0.0
    current_blocker_pwr = st.session_state.rx_blocker_pin
    
    for i, node in enumerate(st.session_state.rx_nodes):
        g_lin = 10 ** (node['gain'] / 10.0)
        f_lin = 10 ** (node['nf'] / 10.0)
        
        sys_f_lin += (f_lin - 1.0) / cum_gain_lin
        cum_gain_lin *= g_lin
        cum_gain_db += node['gain']
        
        node['cum_gain'] = cum_gain_db
        node['sys_nf'] = 10 * math.log10(sys_f_lin + 1.0) if (sys_f_lin + 1.0) > 0 else 0.0
        
        node['blocker_in'] = current_blocker_pwr
        node['is_fail'] = current_blocker_pwr > node.get('limit', 0.0) 
        current_blocker_pwr += node['gain'] 
        
    k = 1.380649e-23
    t_kelvin = st.session_state.rx_temp + 273.15
    bw_hz = st.session_state.rx_bw * 1e6
    
    if bw_hz > 0:
        psd_dbm_hz = 10 * math.log10(k * t_kelvin * 1000)
        thermal_noise = psd_dbm_hz + 10 * math.log10(bw_hz)
        final_sys_nf = st.session_state.rx_nodes[-1]['sys_nf'] if st.session_state.rx_nodes else 0.0
        sensitivity = thermal_noise + final_sys_nf + st.session_state.rx_snr
        return psd_dbm_hz, thermal_noise, final_sys_nf, sensitivity
    return 0, 0, 0, 0

# ==========================================
# [4] Visualization: Dynamic Graphviz Topology
# ==========================================
def render_tx_topology():
    calculate_tx_chain() 
    graph = graphviz.Digraph(engine="dot")
    graph.attr(rankdir="LR", bgcolor="#0f172a", fontcolor="white", nodesep="0.5")
    
    nodes = st.session_state.tx_nodes
    for i, node in enumerate(nodes):
        bg_color = "#ef4444" if node.get('is_fail', False) else "#1e293b"
        border_color = "#fca5a5" if node.get('is_fail', False) else "#f59e0b"
        graph.attr("node", shape="box", style="filled,rounded", color=border_color, fillcolor=bg_color, fontcolor="white", fontname="Arial")
        
        label = f"<<B>{node['name']}</B><BR/>"
        if node["type"] == "source": label += f"<FONT POINT-SIZE='10'>Set Pout: {node['gain']} dBm</FONT><BR/>"
        else: label += f"<FONT POINT-SIZE='10'>Gain/Loss: {node['gain']} dB</FONT><BR/>"
            
        lim_lbl = "MaxPin" if node.get('limit_mode') == 'input' else "P1dB"
        label += f"<FONT POINT-SIZE='10' COLOR='#cbd5e1'>{lim_lbl}: {node['limit']} dBm</FONT><BR/>"
        
        fail_str = "<B COLOR='#fef08a'> (OVERLOAD!)</B>" if node.get('is_fail') else ""
        label += f"<FONT POINT-SIZE='11' COLOR='#38bdf8'>Peak Pout: {node.get('p_peak_out', 0):.1f} dBm</FONT>{fail_str}>"
        
        graph.node("tx_"+str(node["id"]), label=label)
        if i > 0: graph.edge("tx_"+str(nodes[i-1]["id"]), "tx_"+str(node["id"]), color="#94a3b8", penwidth="2")

    st.graphviz_chart(graph, use_container_width=False)
    if nodes:
        st.info(f"**Antenna Port Final Output** ➔ Avg Power: **{nodes[-1].get('p_avg_out', 0):.2f} dBm** | Peak Power: **{nodes[-1].get('p_peak_out', 0):.2f} dBm**")

def render_rx_topology():
    psd, thermal, final_nf, sens = calculate_rx_chain() 
    graph = graphviz.Digraph(engine="dot")
    graph.attr(rankdir="LR", bgcolor="#0f172a", fontcolor="white", nodesep="0.5")
    
    nodes = st.session_state.rx_nodes
    for i, node in enumerate(nodes):
        bg_color = "#ef4444" if node.get('is_fail', False) else "#1e293b"
        border_color = "#fca5a5" if node.get('is_fail', False) else "#38bdf8"
        graph.attr("node", shape="box", style="filled,rounded", color=border_color, fillcolor=bg_color, fontcolor="white", fontname="Arial")
        
        label = f"<<B>{node['name']}</B><BR/>"
        label += f"<FONT POINT-SIZE='10'>Gain/Loss: {node['gain']} dB</FONT><BR/>"
        label += f"<FONT POINT-SIZE='10'>Local NF: {node['nf']} dB</FONT><BR/>"
        label += f"<FONT POINT-SIZE='10' COLOR='#cbd5e1'>Max Input: {node.get('limit', 0)} dBm</FONT><BR/>"
        
        label += f"<FONT POINT-SIZE='11' COLOR='#a855f7'>Cum. Gain: {node.get('cum_gain', 0):.2f} dB</FONT><BR/>"
        label += f"<FONT POINT-SIZE='11' COLOR='#f472b6'>Sys NF: {node.get('sys_nf', 0):.2f} dB</FONT><BR/>"
        
        fail_str = "<B COLOR='#fef08a'> (BLOCKING!)</B>" if node.get('is_fail') else ""
        label += f"<FONT POINT-SIZE='11' COLOR='#ff8a65'>Blocker In: {node.get('blocker_in', 0):.2f} dBm</FONT>{fail_str}>"
        
        graph.node("rx_"+str(node["id"]), label=label)
        if i > 0: graph.edge("rx_"+str(nodes[i-1]["id"]), "rx_"+str(node["id"]), color="#94a3b8", penwidth="2")

    st.graphviz_chart(graph, use_container_width=False)
    
    if nodes:
        if st.session_state.rx_gps_mode:
            cn0_130 = -130.0 - psd - final_nf
            cn0_160 = -160.0 - psd - final_nf
            st.info(f"**🌍 GPS/GNSS C/N0 Evaluation** ➔ @-130dBm (Strong): **{cn0_130:.2f} dB-Hz** | @-160dBm (Weak): **{cn0_160:.2f} dB-Hz** *(Sys NF: {final_nf:.2f} dB | PSD: {psd:.2f} dBm/Hz)*")
        else:
            st.success(f"**🎯 Receiver Final Sensitivity** ➔ **{sens:.2f} dBm** *(Sys NF: {final_nf:.2f} dB | Thermal Floor: {thermal:.2f} dBm)*")

# ==========================================
# [5] AI Parser & CSV Export/Import Modules
# ==========================================
def parse_datasheet_with_ai(file, api_key, query):
    text_content = ""
    with pdfplumber.open(file) as pdf:
        for i in range(min(15, len(pdf.pages))):
            tables = pdf.pages[i].extract_tables()
            if tables:
                for table in tables:
                    for row in table:
                        text_content += "| " + " | ".join([str(cell).replace("\n", " ").strip() if cell else "" for cell in row]) + " |\n"
            text_content += pdf.pages[i].extract_text() + "\n"

    prompt = f"""You are an RF data engineer. Extract: "{query}"
    RULES: Return ONLY a flat JSON dictionary. Keys MUST follow [Path]_[Parameter]. Convert Watts to dBm (10*log10(W*1000)). Values MUST be floats.
    Datasheet: {text_content[:35000]}"""

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    data = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.0}}
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"), headers={"Content-Type": "application/json"})
    
    with urllib.request.urlopen(req) as response:
        res_text = json.loads(response.read().decode("utf-8"))["candidates"][0]["content"]["parts"][0]["text"].strip()
        if res_text.startswith("`"):
            lines = res_text.split("\n")
            if len(lines) >= 3: res_text = "\n".join(lines[1:-1]).strip()
        return json.loads(res_text)

# --- Tx CSV IO ---
def convert_tx_csv():
    calculate_tx_chain() 
    df = pd.DataFrame([{
        "Band": st.session_state.tx_band, "Stage": n['id'], "Name": n['name'], "Type": n['type'].lower(),
        "Gain/Pin(dB/dBm)": n['gain'], "Limit(dBm)": n['limit'],
        "P_avg_out": round(n.get('p_avg_out',0),2), "P_peak_out": round(n.get('p_peak_out',0),2),
        "Status": "OVERLOAD" if n.get('is_fail') else "PASS"
    } for n in st.session_state.tx_nodes])
    return df.to_csv(index=False).encode('utf-8-sig')

def import_tx_csv(uploaded_file):
    try:
        df = pd.read_csv(uploaded_file)
        if "Band" in df.columns and not df.empty:
            st.session_state.tx_band = str(df.iloc[0]["Band"])
        new_nodes = []
        for index, row in df.iterrows():
            node_type = str(row.get("Type", "amp")).lower()
            limit_mode = "input" if node_type in ["filter", "trace"] else "output"
            new_nodes.append({
                "id": int(row.get("Stage", index)),
                "name": str(row.get("Name", f"Node {index}")),
                "type": node_type,
                "gain": float(row.get("Gain/Pin(dB/dBm)", 0.0)),
                "limit": float(row.get("Limit(dBm)", 30.0)),
                "limit_mode": limit_mode
            })
        st.session_state.tx_nodes = new_nodes
        return True
    except Exception as e:
        return False

# --- Rx CSV IO ---
def convert_rx_csv():
    psd, thermal, final_nf, sens = calculate_rx_chain() 
    export_data = []
    
    if st.session_state.rx_gps_mode:
        cn0_130 = -130.0 - psd - final_nf
        cn0_160 = -160.0 - psd - final_nf
        sens_val = "N/A"
        cn0_130_val = round(cn0_130, 2)
        cn0_160_val = round(cn0_160, 2)
    else:
        sens_val = round(sens, 2)
        cn0_130_val = "N/A"
        cn0_160_val = "N/A"

    export_data.append({
        "Band": st.session_state.rx_band, "Stage": "META", "Name": "System Parameters", "Type": "meta",
        "Gain/Loss(dB)": st.session_state.rx_bw, "NF(dB)": st.session_state.rx_snr, 
        "Limit(dBm)": "", "Blocker_In(dBm)": st.session_state.rx_blocker_pin,
        "Cum_Gain(dB)": st.session_state.rx_temp, "Sys_NF(dB)": round(final_nf, 2),
        "Sensitivity(dBm)": sens_val, 
        "C/N0_@-130dBm(dB-Hz)": cn0_130_val,
        "C/N0_@-160dBm(dB-Hz)": cn0_160_val,
        "GPS_Mode": st.session_state.rx_gps_mode, "Status": ""
    })
    
    for n in st.session_state.rx_nodes:
        export_data.append({
            "Band": st.session_state.rx_band, "Stage": n['id'], "Name": n['name'], "Type": n['type'].lower(),
            "Gain/Loss(dB)": n['gain'], "NF(dB)": n['nf'], "Limit(dBm)": n.get('limit', 0.0),
            "Blocker_In(dBm)": round(n.get('blocker_in', 0), 2),
            "Cum_Gain(dB)": round(n.get('cum_gain',0),2), "Sys_NF(dB)": round(n.get('sys_nf',0),2),
            "Sensitivity(dBm)": "", "C/N0_@-130dBm(dB-Hz)": "", "C/N0_@-160dBm(dB-Hz)": "",
            "GPS_Mode": "", "Status": "BLOCKING" if n.get('is_fail', False) else "PASS"
        })
    return pd.DataFrame(export_data).to_csv(index=False).encode('utf-8-sig')

def import_rx_csv(uploaded_file):
    try:
        df = pd.read_csv(uploaded_file)
        new_nodes = []
        for index, row in df.iterrows():
            stage = str(row.get("Stage", ""))
            if stage == "META":
                st.session_state.rx_band = str(row.get("Band", st.session_state.rx_band))
                st.session_state.rx_bw = float(row.get("Gain/Loss(dB)", 10.0))
                st.session_state.rx_snr = float(row.get("NF(dB)", -1.0))
                st.session_state.rx_temp = float(row.get("Cum_Gain(dB)", 25.0))
                st.session_state.rx_blocker_pin = float(row.get("Blocker_In(dBm)", -20.0)) 
                st.session_state.rx_gps_mode = str(row.get("GPS_Mode", "False")).lower() == "true"
                continue
            
            node_type = str(row.get("Type", "amp")).lower()
            new_nodes.append({
                "id": int(float(row.get("Stage", index))),
                "name": str(row.get("Name", f"Node {index}")),
                "type": node_type,
                "gain": float(row.get("Gain/Loss(dB)", 0.0)),
                "nf": float(row.get("NF(dB)", 0.0)),
                "limit": float(row.get("Limit(dBm)", 10.0)) 
            })
        st.session_state.rx_nodes = new_nodes
        return True
    except Exception as e:
        return False

# ==========================================
# [6] Sidebar: AI Engine & PLM
# ==========================================
with st.sidebar:
    st.header("🤖 AI PDF Agent")
    api_key_input = st.text_input("Gemini API Key", type="password")
    uploaded_pdf = st.file_uploader("Select PDF Datasheet", type=["pdf"])
    
    preset_query = st.radio("Smart Prompts", [
        "🎛️ Passive (Loss / Max Pin)", "🔋 Power Amp PA (Gain / P1dB)", "📉 LNA (Gain / NF / Max Pin)", "🔄 Mixer (Gain / NF / IIP3)"
    ])
    
    default_prompt = ""
    if "Passive" in preset_query: default_prompt = "Extract the Insertion Loss and Max Input Power. Distinguish between Tx/Rx if applicable."
    elif "PA" in preset_query: default_prompt = "Extract the Gain and Output P1dB of this amplifier."
    elif "LNA" in preset_query: default_prompt = "Extract the Gain, Noise Figure (NF), and Max Input Power of this LNA."
    elif "Mixer" in preset_query: default_prompt = "Extract the Conversion Gain, Noise Figure (NF), and Input P1dB of this Mixer."
        
    custom_query = st.text_area("Fine-tune Prompt:", value=default_prompt, height=80)
    if st.button("🚀 Start AI Extraction", type="primary", use_container_width=True):
        if not api_key_input or not uploaded_pdf: st.error("Please ensure both API Key and PDF are provided.")
        else:
            with st.spinner("AI is parsing the document..."):
                try:
                    clean_key = re.sub(r"^api\s*key\s*:?\s*", "", api_key_input, flags=re.IGNORECASE).replace(" ", "").strip()
                    st.session_state.ai_results = parse_datasheet_with_ai(uploaded_pdf, clean_key, custom_query)
                    st.success("Parsing Complete!")
                except Exception as e: st.error(f"Parsing Failed: {str(e)}")

    st.markdown("---")
    st.subheader("📚 PLM Component Library")
    plm_file = st.file_uploader("Upload Component CSV", type=["csv"], key="plm_csv")
    if plm_file:
        try:
            st.session_state.plm_db = pd.read_csv(plm_file)
            st.success(f"Successfully loaded {len(st.session_state.plm_db)} components!")
        except: st.error("CSV Format Error")

# ==========================================
# [7] Main Panel: Dual Mode Switcher
# ==========================================
st.title("RF Link Budget Architecture (Web Edition)")

mode = st.radio("🔄 Operation Mode Switch", ["📡 Tx Chain", "🛰️ Rx Chain"], horizontal=True)

# ------------------------------------------
# 🔴 Mode A: Tx Chain
# ------------------------------------------
if "Tx" in mode:
    col_band, col_papr = st.columns(2)
    st.session_state.tx_band = col_band.text_input("📡 Tx Band / System Name:", value=st.session_state.tx_band)
    papr_options = {"CW (0 dB)": 0.0, "DFT-S-OFDM (5.5 dB)": 5.5, "CP-OFDM (8.5 dB)": 8.5, "WiFi 7 MCS13 (9.0 dB)": 9.0}
    st.session_state.tx_papr = papr_options[col_papr.selectbox("🌊 Waveform (PAPR):", list(papr_options.keys()), index=2)]
    
    render_tx_topology()
    st.markdown("---")
    
    tab_hitl, tab_manual, tab_csv = st.tabs(["🔗 AI Parameter Injection", "🛠️ Manual Edit & Nodes", "💾 Export & Import CSV"])
    
    with tab_hitl:
        if st.session_state.ai_results:
            colA, colB = st.columns([1, 1])
            with colA: st.json(st.session_state.ai_results)
            with colB:
                selected_val = st.session_state.ai_results[st.selectbox("Select AI Data", list(st.session_state.ai_results.keys()))]
                node_options = {f"[{n['id']}] {n['name']}": n for n in st.session_state.tx_nodes}
                target_node = node_options[st.selectbox("Select Target Tx Component", list(node_options.keys()))]
                mapping_target = st.selectbox("Write Attribute", ["Gain (Positive)", "Loss (Convert to Negative)", "Limit (Max Input / P1dB)"])
                
                if st.button("⚡ Inject Tx Parameters & Recalculate", type="primary", use_container_width=True):
                    for n in st.session_state.tx_nodes:
                        if n["id"] == target_node["id"]:
                            if "Loss" in mapping_target: n["gain"] = -abs(float(selected_val))
                            elif "Gain" in mapping_target: n["gain"] = float(selected_val)
                            elif "Limit" in mapping_target: n["limit"] = float(selected_val)
                    st.rerun()
        else: st.info("Please upload a datasheet and run AI extraction from the sidebar first.")

    with tab_manual:
        c1, c2, c3, c4 = st.columns(4)
        if c1.button("➕ Amplifier (PA)"): st.session_state.tx_nodes.append({"id": len(st.session_state.tx_nodes), "name": "New PA", "gain": 10.0, "limit": 20.0, "type": "amp", "limit_mode": "output"}); st.rerun() 
        if c2.button("➕ Passive (Filter)"): st.session_state.tx_nodes.append({"id": len(st.session_state.tx_nodes), "name": "New Filter", "gain": -1.0, "limit": 30.0, "type": "filter", "limit_mode": "input"}); st.rerun() 
        if c3.button("➕ Trace (PCB)"): st.session_state.tx_nodes.append({"id": len(st.session_state.tx_nodes), "name": "PCB Trace", "gain": -0.5, "limit": 50.0, "type": "trace", "limit_mode": "input"}); st.rerun() 
        if c4.button("🗑️ Remove Last Node"): 
            if len(st.session_state.tx_nodes) > 1: st.session_state.tx_nodes.pop(); st.rerun()
            
        for i, n in enumerate(st.session_state.tx_nodes):
            with st.expander(f"{n['name']} (ID: {n['id']})"):
                cc1, cc2, cc3 = st.columns(3)
                new_name = cc1.text_input("Name", value=n['name'], key=f"t_n_{i}")
                new_gain = cc2.number_input("Gain/Loss/Pin (dB)", value=float(n['gain']), key=f"t_g_{i}")
                new_limit = cc3.number_input("Limit (P1dB/MaxPin)", value=float(n['limit']), key=f"t_l_{i}")
                if cc1.button("💾 Update", key=f"t_b_{i}"):
                    n['name'], n['gain'], n['limit'] = new_name, new_gain, new_limit; st.rerun()

    with tab_csv:
        st.markdown("### 📥 Export Architecture Report")
        st.download_button("💾 Export Tx Link Budget Report (CSV)", data=convert_tx_csv(), file_name=f"Tx_Budget_{st.session_state.tx_band}.csv", mime="text/csv", use_container_width=True)
        st.markdown("---")
        st.markdown("### 📤 Load Saved Configuration")
        uploaded_tx_csv = st.file_uploader("📂 Upload saved Tx configuration", type=["csv"], key="tx_csv_upload")
        if uploaded_tx_csv:
            if st.button("✅ Confirm Tx Configuration", use_container_width=True):
                if import_tx_csv(uploaded_tx_csv): st.success("Tx configuration loaded successfully!"); st.rerun()
                else: st.error("Load failed: File format mismatch.")

# ------------------------------------------
# 🔵 Mode B: Rx Chain
# ------------------------------------------
else:
    st.session_state.rx_gps_mode = st.toggle("🌍 Enable GPS/GNSS Receive Mode (Fixed evaluation at -130/-160dBm for C/N0)", value=st.session_state.rx_gps_mode)
    
    c_band, c_bw, c_snr, c_temp, c_blk = st.columns(5)
    st.session_state.rx_band = c_band.text_input("🛰️ Rx Band / System:", value=st.session_state.rx_band)
    st.session_state.rx_bw = c_bw.number_input("Bandwidth BW (MHz):", value=st.session_state.rx_bw, min_value=0.1)
    st.session_state.rx_snr = c_snr.number_input("Demod SNR (dB):", value=st.session_state.rx_snr)
    st.session_state.rx_temp = c_temp.number_input("Temperature (°C):", value=st.session_state.rx_temp)
    st.session_state.rx_blocker_pin = c_blk.number_input("🚨 Blocker Source (dBm):", value=st.session_state.rx_blocker_pin)
    
    render_rx_topology()
    st.markdown("---")
    
    tab_hitl, tab_manual, tab_csv, tab_mimo = st.tabs(["🔗 AI Parameter Injection", "🛠️ Manual Edit & Nodes", "💾 Export & Import CSV", "🔢 MIMO Sensitivity Calc"])
    
    with tab_hitl:
        if st.session_state.ai_results:
            colA, colB = st.columns([1, 1])
            with colA: st.json(st.session_state.ai_results)
            with colB:
                selected_val = st.session_state.ai_results[st.selectbox("Select AI Data", list(st.session_state.ai_results.keys()), key="rx_ai")]
                node_options = {f"[{n['id']}] {n['name']}": n for n in st.session_state.rx_nodes}
                target_node = node_options[st.selectbox("Select Target Rx Component", list(node_options.keys()))]
                mapping_target = st.selectbox("Write Attribute", ["Gain (Positive)", "Loss (Convert to Negative)", "Noise Figure (NF)", "Limit (Max Input / P1dB)"])
                
                if st.button("⚡ Inject Rx Parameters & Recalculate", type="primary", use_container_width=True):
                    for n in st.session_state.rx_nodes:
                        if n["id"] == target_node["id"]:
                            if "Loss" in mapping_target: n["gain"] = -abs(float(selected_val))
                            elif "Gain" in mapping_target: n["gain"] = float(selected_val)
                            elif "NF" in mapping_target: n["nf"] = float(selected_val)
                            elif "Limit" in mapping_target: n["limit"] = float(selected_val)
                    st.rerun()
        else: st.info("Please upload a datasheet and run AI extraction from the sidebar first.")

    with tab_manual:
        c1, c2, c3, c4, c5 = st.columns(5)
        if c1.button("➕ Ant Port"): st.session_state.rx_nodes.append({"id": len(st.session_state.rx_nodes), "name": "Ant Port", "gain": -0.5, "nf": 0.5, "limit": 50.0, "type": "trace"}); st.rerun() 
        if c2.button("➕ LNA"): st.session_state.rx_nodes.append({"id": len(st.session_state.rx_nodes), "name": "New LNA", "gain": 15.0, "nf": 1.2, "limit": -5.0, "type": "amp"}); st.rerun() 
        if c3.button("➕ Passive (Filter/Mixer)"): st.session_state.rx_nodes.append({"id": len(st.session_state.rx_nodes), "name": "New Filter", "gain": -2.0, "nf": 2.0, "limit": 30.0, "type": "filter"}); st.rerun() 
        if c4.button("➕ Trace (PCB)"): st.session_state.rx_nodes.append({"id": len(st.session_state.rx_nodes), "name": "PCB Trace", "gain": -0.5, "nf": 0.5, "limit": 50.0, "type": "trace"}); st.rerun() 
        if c5.button("🗑️ Remove Last Node"): 
            if len(st.session_state.rx_nodes) > 1: st.session_state.rx_nodes.pop(); st.rerun()
            
        for i, n in enumerate(st.session_state.rx_nodes):
            with st.expander(f"{n['name']} (ID: {n['id']})"):
                cc1, cc2, cc3, cc4 = st.columns(4) 
                new_name = cc1.text_input("Name", value=n['name'], key=f"r_n_{i}")
                new_gain = cc2.number_input("Gain/Loss (dB)", value=float(n['gain']), key=f"r_g_{i}")
                new_nf = cc3.number_input("Noise Figure (NF)", value=float(n['nf']), key=f"r_f_{i}")
                new_limit = cc4.number_input("Limit (MaxPin dBm)", value=float(n.get('limit', 0.0)), key=f"r_l_{i}")
                if cc1.button("💾 Update", key=f"r_b_{i}"):
                    n['name'], n['gain'], n['nf'], n['limit'] = new_name, new_gain, new_nf, new_limit; st.rerun()

    with tab_csv:
        st.markdown("### 📥 Export Architecture Report")
        st.download_button("💾 Export Rx Link Budget Report (CSV)", data=convert_rx_csv(), file_name=f"Rx_Budget_{st.session_state.rx_band}.csv", mime="text/csv", use_container_width=True)
        st.markdown("---")
        st.markdown("### 📤 Load Saved Configuration")
        uploaded_rx_csv = st.file_uploader("📂 Upload saved Rx configuration", type=["csv"], key="rx_csv_upload")
        if uploaded_rx_csv:
            if st.button("✅ Confirm Rx Configuration", use_container_width=True):
                if import_rx_csv(uploaded_rx_csv): st.success("Rx configuration loaded successfully!"); st.rerun()
                else: st.error("Load failed: File format mismatch.")

    with tab_mimo:
        st.markdown("### 🔢 MIMO Receiver Effective Sensitivity")
        st.markdown("Upload previous Rx CSV reports for each antenna path. The system will use **MRC (Maximal Ratio Combining)** to calculate the final MIMO sensitivity and diversity gain.")
        
        mimo_mode = st.radio("Select MIMO System Architecture", ["2x2 MIMO", "4x4 MIMO"], horizontal=True)
        num_ants = 4 if "4x4" in mimo_mode else 2
        
        cols = st.columns(num_ants)
        sens_vals = []
        
        for i in range(num_ants):
            with cols[i]:
                st.markdown(f"**Antenna {i+1} (PRx/DRx)**")
                file = st.file_uploader("Upload Rx Report (CSV)", type=["csv"], key=f"mimo_csv_{i}")
                val = None
                if file:
                    try:
                        df_mimo = pd.read_csv(file)
                        if "Stage" in df_mimo.columns and "Sensitivity(dBm)" in df_mimo.columns:
                            meta_row = df_mimo[df_mimo["Stage"] == "META"]
                            if not meta_row.empty:
                                v = meta_row.iloc[0]["Sensitivity(dBm)"]
                                if pd.notna(v) and str(v).strip() != "" and v != "N/A":
                                    val = float(v)
                    except:
                        pass
                
                if val is not None:
                    st.info(f"Sens: **{val}** dBm")
                    sens_vals.append(val)
                else:
                    st.warning("Waiting for upload...")
                    
        if len(sens_vals) == num_ants:
            linear_sum = sum([10**(-v/10.0) for v in sens_vals])
            mimo_sens = -10 * math.log10(linear_sum)
            best_single = min(sens_vals)
            mimo_gain = best_single - mimo_sens
            
            st.markdown("---")
            st.success(f"### 🎯 {mimo_mode} Effective Sensitivity: **{mimo_sens:.2f} dBm**")
            st.info(f"💡 **Diversity Gain** vs Best Single Antenna ({best_single} dBm): **{mimo_gain:.2f} dB**")
