// API base URL - use relative path to work from any host
const API_URL = '/api';

// Global state
let currentSessionId = null;
// Bumped on every "New Chat" so responses to queries from a previous chat are ignored
let chatGeneration = 0;

// DOM elements
let chatMessages, chatInput, sendButton, newChatButton, totalCourses, courseTitles;

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    // Get DOM elements after page loads
    chatMessages = document.getElementById('chatMessages');
    chatInput = document.getElementById('chatInput');
    sendButton = document.getElementById('sendButton');
    newChatButton = document.getElementById('newChatButton');
    totalCourses = document.getElementById('totalCourses');
    courseTitles = document.getElementById('courseTitles');
    
    setupThemeToggle();
    setupEventListeners();
    createNewSession();
    loadCourseStats();
});

// Event Listeners
function setupEventListeners() {
    // Chat functionality
    sendButton.addEventListener('click', sendMessage);
    chatInput.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') sendMessage();
    });

    // New chat
    newChatButton.addEventListener('click', startNewChat);

    // Suggested questions
    document.querySelectorAll('.suggested-item').forEach(button => {
        button.addEventListener('click', (e) => {
            const question = e.target.getAttribute('data-question');
            chatInput.value = question;
            sendMessage();
        });
    });
}


// Theme toggle
const THEME_STORAGE_KEY = 'theme';
let themeTransitionTimer = null;

function getTheme() {
    return document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
}

// Keep the button's accessible name in sync: it names the action, not the state
function updateThemeToggleLabel(button, theme) {
    const label = theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme';
    button.setAttribute('aria-label', label);
    button.setAttribute('title', label);
}

function applyTheme(theme, animate) {
    const root = document.documentElement;
    if (animate) {
        // Crossfade colors only during the switch (see .theme-transition in style.css)
        root.classList.add('theme-transition');
        clearTimeout(themeTransitionTimer);
        themeTransitionTimer = setTimeout(() => root.classList.remove('theme-transition'), 350);
    }
    root.setAttribute('data-theme', theme);
    try {
        localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch (e) {
        // Storage unavailable (e.g. privacy mode): theme still applies for this page
    }
}

function setupThemeToggle() {
    const button = document.getElementById('themeToggle');
    if (!button) return;
    updateThemeToggleLabel(button, getTheme());
    // A native <button> already handles Enter/Space and Tab focus
    button.addEventListener('click', () => {
        const next = getTheme() === 'light' ? 'dark' : 'light';
        applyTheme(next, true);
        updateThemeToggleLabel(button, next);
    });
}


// Chat Functions
async function sendMessage() {
    const query = chatInput.value.trim();
    if (!query) return;

    const generation = chatGeneration;
    const isStale = () => generation !== chatGeneration;

    // Disable input
    chatInput.value = '';
    chatInput.disabled = true;
    sendButton.disabled = true;

    // Add user message
    addMessage(query, 'user');

    // Add loading message - create a unique container for it
    const loadingMessage = createLoadingMessage();
    chatMessages.appendChild(loadingMessage);
    chatMessages.scrollTop = chatMessages.scrollHeight;

    try {
        const response = await fetch(`${API_URL}/query`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                query: query,
                session_id: currentSessionId
            })
        });

        if (!response.ok) throw new Error('Query failed');

        const data = await response.json();

        // User started a new chat while this was in flight: drop the answer,
        // and discard the session if this request was the one that created it
        if (isStale()) {
            if (data.session_id && data.session_id !== currentSessionId) {
                deleteSession(data.session_id);
            }
            return;
        }

        // Update session ID if new
        if (!currentSessionId) {
            currentSessionId = data.session_id;
        }

        // Replace loading message with response
        loadingMessage.remove();
        addMessage(data.answer, 'assistant', data.sources);

    } catch (error) {
        if (isStale()) return;
        // Replace loading message with error
        loadingMessage.remove();
        addMessage(`Error: ${error.message}`, 'assistant');
    } finally {
        // A newer chat has already reset the input; don't steal focus or state
        if (isStale()) return;
        chatInput.disabled = false;
        sendButton.disabled = false;
        chatInput.focus();
    }
}

function createLoadingMessage() {
    const messageDiv = document.createElement('div');
    messageDiv.className = 'message assistant';
    messageDiv.innerHTML = `
        <div class="message-content">
            <div class="loading">
                <span></span>
                <span></span>
                <span></span>
            </div>
        </div>
    `;
    return messageDiv;
}

function addMessage(content, type, sources = null, isWelcome = false) {
    const messageId = Date.now();
    const messageDiv = document.createElement('div');
    messageDiv.className = `message ${type}${isWelcome ? ' welcome-message' : ''}`;
    messageDiv.id = `message-${messageId}`;
    
    // Convert markdown to HTML for assistant messages
    const displayContent = type === 'assistant' ? marked.parse(content) : escapeHtml(content);
    
    let html = `<div class="message-content">${displayContent}</div>`;
    
    if (sources && sources.length > 0) {
        const groups = groupSources(sources);
        const count = groups.reduce((n, g) => n + g.items.length, 0);
        html += `
            <details class="sources-collapsible">
                <summary class="sources-header">Sources <span class="sources-count">${count}</span></summary>
                <div class="sources-content">${groups.map(renderSourceGroup).join('')}</div>
            </details>
        `;
    }
    
    messageDiv.innerHTML = html;
    chatMessages.appendChild(messageDiv);
    chatMessages.scrollTop = chatMessages.scrollHeight;
    
    return messageId;
}

// Helper function to escape HTML for user messages
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// Escape a value for use inside a double-quoted HTML attribute
function escapeAttr(text) {
    return escapeHtml(text).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// Group sources by course, merge duplicate lessons, and sort lessons by number
function groupSources(sources) {
    const groups = new Map();
    for (const raw of sources) {
        const s = typeof raw === 'string' ? { text: raw } : raw;
        const course = s.course_title || s.text;
        const lesson = Number.isInteger(s.lesson_number) ? s.lesson_number : null;
        const label = lesson !== null ? `Lesson ${lesson}` : (s.course_title ? 'Course page' : s.text);
        if (!groups.has(course)) groups.set(course, new Map());
        const items = groups.get(course);
        if (!items.has(label)) items.set(label, { lesson, label, url: s.url });
    }
    return [...groups].map(([course, items]) => ({
        course,
        items: [...items.values()].sort((a, b) => (a.lesson ?? -1) - (b.lesson ?? -1)),
    }));
}

const PLAY_ICON = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 1.8v8.4a.6.6 0 0 0 .9.5l6.6-4.2a.6.6 0 0 0 0-1L3.9 1.3a.6.6 0 0 0-.9.5z"/></svg>';

// Render one course's sources: course title once, then one chip per lesson.
// Links show only the label; the URL stays hidden in the href.
function renderSourceGroup({ course, items }) {
    const chips = items.map(({ label, url }) => {
        if (typeof url === 'string' && /^https?:\/\//i.test(url)) {
            return `<a class="source-chip" href="${escapeAttr(url)}" target="_blank" rel="noopener noreferrer"
                aria-label="${escapeAttr(`${course}, ${label} (opens in a new tab)`)}">${PLAY_ICON}<span>${escapeHtml(label)}</span></a>`;
        }
        return `<span class="source-chip source-chip--plain">${escapeHtml(label)}</span>`;
    }).join('');
    return `<div class="source-group"><div class="source-course">${escapeHtml(course)}</div><div class="source-chips">${chips}</div></div>`;
}

// Removed removeMessage function - no longer needed since we handle loading differently

async function createNewSession() {
    currentSessionId = null;
    chatMessages.innerHTML = '';
    addMessage('Welcome to the Course Materials Assistant! I can help you with questions about courses, lessons and specific content. What would you like to know?', 'assistant', null, true);
}

// Reset the conversation in place: clear the UI, abandon any in-flight query,
// and tell the backend to drop the old session's history.
// The backend creates a fresh session on the next query.
function startNewChat() {
    const oldSessionId = currentSessionId;
    chatGeneration++;

    createNewSession();

    chatInput.value = '';
    chatInput.disabled = false;
    sendButton.disabled = false;
    chatInput.focus();

    if (oldSessionId) deleteSession(oldSessionId);
}

// Fire-and-forget cleanup of a backend session
function deleteSession(sessionId) {
    fetch(`${API_URL}/session/${encodeURIComponent(sessionId)}`, { method: 'DELETE' })
        .catch(error => console.warn('Failed to delete session:', error));
}

// Load course statistics
async function loadCourseStats() {
    try {
        console.log('Loading course stats...');
        const response = await fetch(`${API_URL}/courses`);
        if (!response.ok) throw new Error('Failed to load course stats');
        
        const data = await response.json();
        console.log('Course data received:', data);
        
        // Update stats in UI
        if (totalCourses) {
            totalCourses.textContent = data.total_courses;
        }
        
        // Update course titles
        if (courseTitles) {
            if (data.course_titles && data.course_titles.length > 0) {
                courseTitles.innerHTML = data.course_titles
                    .map(title => `<div class="course-title-item">${title}</div>`)
                    .join('');
            } else {
                courseTitles.innerHTML = '<span class="no-courses">No courses available</span>';
            }
        }
        
    } catch (error) {
        console.error('Error loading course stats:', error);
        // Set default values on error
        if (totalCourses) {
            totalCourses.textContent = '0';
        }
        if (courseTitles) {
            courseTitles.innerHTML = '<span class="error">Failed to load courses</span>';
        }
    }
}