import threading

import customtkinter as ctk

from copiloto import chat, temporada_objetivo

FASES = {"Sin pronóstico": None, "Viene El Niño": "nino", "Viene La Niña": "nina", "Neutral": "neutral"}
PROXIMA = f"Próxima ({temporada_objetivo()})"
FECHAS = {"1 de enero (antes)": 0, "1 de julio": 1, "1 de agosto": 2, "1 de septiembre": 3}
TEMPORADAS = {PROXIMA: None, **{f"Simular {a}": a for a in range(2025, 2009, -1)}}

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("green")

app = ctk.CTk()
app.title("AgroCopilot Morelos")
app.geometry("1060x680")

ctk.CTkLabel(app, text="AgroCopilot Morelos", font=("Segoe UI", 24, "bold")).pack(pady=(20, 4))
ctk.CTkLabel(app, text="Pregunta si te conviene sembrar en tu municipio",
             font=("Segoe UI", 13), text_color="gray70").pack(pady=(0, 16))

entrada = ctk.CTkEntry(app, height=40, font=("Segoe UI", 14),
                       placeholder_text="Ej. Soy de Jojutla, quiero sembrar maíz, ¿me conviene?")
entrada.pack(fill="x", padx=24)

opciones = ctk.CTkFrame(app, fg_color="transparent")
opciones.pack(fill="x", padx=24, pady=(10, 0))

ctk.CTkLabel(opciones, text="Pronóstico El Niño:", font=("Segoe UI", 13)).pack(side="left", padx=(0, 6))
fase = ctk.CTkOptionMenu(opciones, values=list(FASES), width=160)
fase.set("Sin pronóstico")
fase.pack(side="left", padx=(0, 20))

ctk.CTkLabel(opciones, text="Temporada:", font=("Segoe UI", 13)).pack(side="left", padx=(0, 6))
temporada = ctk.CTkOptionMenu(opciones, values=list(TEMPORADAS), width=160)
temporada.set(PROXIMA)
temporada.pack(side="left", padx=(0, 20))

ctk.CTkLabel(opciones, text="Fecha de consulta:", font=("Segoe UI", 13)).pack(side="left", padx=(0, 6))
fecha = ctk.CTkOptionMenu(opciones, values=list(FECHAS), width=160)
fecha.set("1 de enero (antes)")
fecha.pack(side="left")

respuesta = ctk.CTkTextbox(app, font=("Segoe UI", 14), wrap="word")
respuesta.pack(fill="both", expand=True, padx=24, pady=16)
respuesta.insert("end", "Escribe tu pregunta y presiona Preguntar.\n\n"
                        "Tip: elige 'Simular 2023' para ver qué habría recomendado el copiloto "
                        "en el año de la sequía y compararlo con lo que pasó en realidad.")
respuesta.configure(state="disabled")


def mostrar(texto):
    respuesta.configure(state="normal")
    respuesta.delete("1.0", "end")
    respuesta.insert("end", texto)
    respuesta.configure(state="disabled")


def preguntar(_evento=None):
    mensaje = entrada.get().strip()
    if not mensaje or boton.cget("state") == "disabled":
        return
    fase_elegida, anio, corte = FASES[fase.get()], TEMPORADAS[temporada.get()], FECHAS[fecha.get()]
    resultado = []

    def trabajo():  # en otro hilo para que la ventana no se congele
        try:
            resultado.append(chat(mensaje, fase_nino=fase_elegida, simular=anio, corte=corte))
        except Exception as error:
            resultado.append(f"Ocurrió un error: {error}")

    def revisar():
        if hilo.is_alive():
            app.after(100, revisar)
            return
        mostrar(f"Tú: {mensaje}\n\nAgroCopilot: {resultado[0]}")
        boton.configure(state="normal")
        entrada.delete(0, "end")

    boton.configure(state="disabled")
    mostrar("Consultando...")
    hilo = threading.Thread(target=trabajo, daemon=True)
    hilo.start()
    revisar()


boton = ctk.CTkButton(app, text="Preguntar", height=40, font=("Segoe UI", 14, "bold"),
                      command=preguntar)
boton.pack(pady=(0, 20))
entrada.bind("<Return>", preguntar)

app.mainloop()
