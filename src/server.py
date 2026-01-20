from flask import Flask, request, jsonify, send_from_directory, render_template
import openai
import json
import os

app = Flask(__name__)

# לקוח OpenAI
client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

@app.route('/')
def index():
    return render_template('index.html')
# SYSTEM PROMPT – רק לאפליקציה הזו
SYSTEM_PROMPT = """
אתה עוזר שמתמחה אך ורק בתחום מתכונים.
אם שואלים על נושא אחר – סרב בנימוס.
ענה בעברית.
"""

# זיכרון שיחה (פשוט – לכל השרת)
messages = [
    {"role": "system", "content": SYSTEM_PROMPT}
]

@app.route('/chat', methods=['POST'])
def chat():
    user_input = request.json.get('message')

    if not user_input:
        return jsonify({"error": "Missing message"}), 400

    messages.append({"role": "user", "content": user_input})

    response = client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[{"role": "system", "content": SYSTEM_PROMPT},
              {"role": "user", "content": user_input}]
)

    reply = response.choices[0].message.content
    messages.append({"role": "assistant", "content": reply})

    return jsonify({"response": reply})


if __name__ == '__main__':
    print("השרת עולה")
    app.run(debug=True)
