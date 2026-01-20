document.addEventListener('DOMContentLoaded', () => {
    const input = document.getElementById('messageInput');
    const sendBtn = document.getElementById('sendBtn');
    const chatArea = document.getElementById('chatArea');

    async function sendMessage() {
        const message = input.value.trim();
        if (!message) return;

        // הוספת הודעת המשתמש
        const userDiv = document.createElement('div');
        userDiv.className = 'user-message';
        userDiv.textContent = message;
        chatArea.appendChild(userDiv);
        chatArea.scrollTop = chatArea.scrollHeight;

        // ניקוי שדה הקלט
        input.value = '';
        input.focus();

        // הוספת הודעת LOADING
        const loadingDiv = document.createElement('div');
        loadingDiv.className = 'bot-message';
        loadingDiv.textContent = 'טוען…';
        chatArea.appendChild(loadingDiv);
        chatArea.scrollTop = chatArea.scrollHeight;

        try {
            const response = await fetch('/chat', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message })
            });
            const data = await response.json();

            // מחיקת הודעת LOADING
            chatArea.removeChild(loadingDiv);

            // הוספת תגובת ה-GPT
            const botDiv = document.createElement('div');
            botDiv.className = 'bot-message';
            botDiv.textContent = data.response;
            chatArea.appendChild(botDiv);
            chatArea.scrollTop = chatArea.scrollHeight;
        } catch (err) {
            console.error("שגיאה בשליחת ההודעה:", err);
            loadingDiv.textContent = 'שגיאה בטעינה…';
        }
    }

    // שליחה בכפתור
    sendBtn.addEventListener('click', sendMessage);

    // שליחה ב-Enter
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            sendMessage();
        }
    });
});
