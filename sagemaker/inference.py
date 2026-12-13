import json, os, math

def model_fn(model_dir):
    with open(os.path.join(model_dir, "modelo.json")) as f:
        return json.load(f)

def input_fn(body, content_type):
    return json.loads(body)

def _p(m, lr, nino, nina):
    c = m["coef"]
    z = (m["intercepto"] + c["log_ratio"] * lr + c["nino"] * nino + c["nina"] * nina
         + c["ln_x_nino"] * lr * nino + c["ln_x_nina"] * lr * nina)
    return 1 / (1 + math.exp(-z))

def predict_fn(datos, m):
    salida = []
    for c in datos["casos"]:
        lr = math.log(c["agua_rec"] / c["clim_jjas"])
        p_nino = c.get("p_nino", m["frecuencia"]["nino"])
        p_nina = c.get("p_nina", m["frecuencia"]["nina"])
        prob = (p_nino * _p(m, lr, 1, 0) + p_nina * _p(m, lr, 0, 1)
                + (1 - p_nino - p_nina) * _p(m, lr, 0, 0))
        salida.append({"cultivo": c.get("cultivo"), "prob_alcanza": round(prob, 3)})
    return salida

def output_fn(pred, accept):
    return json.dumps(pred), "application/json"
