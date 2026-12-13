package com.h700.input.pinyin;

import android.content.Context;
import android.inputmethodservice.InputMethodService;
import android.text.InputType;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodManager;
import java.io.IOException;
import java.util.HashSet;
import java.util.Locale;

public final class PinyinService extends InputMethodService {
    enum Mode { PINYIN, LATIN, SYMBOL }
    private Mode mode = Mode.PINYIN, previousMode = Mode.PINYIN;
    private boolean upper;
    private Board board;
    private Dictionary dictionary;
    private final StringBuilder spelling = new StringBuilder();
    private String[] words = new String[0];
    private int matchLength, page;
    private final HashSet<Integer> consumed = new HashSet<>();
    static final int PAGE_SIZE = 5;
    static final String LANG = "中/英", SHIFT = "大写", SYM = "符号", SPACE = "空格";
    static final String DEL = "删除", DONE = "完成", IME = "换键盘", PREV = "‹", NEXT = "›";

    @Override public void onCreate() {
        super.onCreate();
        try { dictionary = new Dictionary(getAssets()); }
        catch (IOException e) { throw new IllegalStateException("拼音词库载入失败", e); }
    }
    @Override public boolean onEvaluateFullscreenMode() { return false; }
    @Override public boolean onEvaluateInputViewShown() { return true; }
    @Override public View onCreateInputView() { board = new Board(this); return board; }
    @Override public void onStartInput(EditorInfo info, boolean restarting) {
        super.onStartInput(info, restarting);
        if (restarting) return;
        int cls = info.inputType & InputType.TYPE_MASK_CLASS;
        int variation = info.inputType & InputType.TYPE_MASK_VARIATION;
        boolean password = variation == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
                variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
                variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD;
        mode = cls == InputType.TYPE_CLASS_NUMBER || cls == InputType.TYPE_CLASS_PHONE ||
                cls == InputType.TYPE_CLASS_DATETIME ? Mode.SYMBOL :
                password || getSharedPreferences("input", MODE_PRIVATE).getBoolean("latin",false) ? Mode.LATIN : Mode.PINYIN;
        previousMode = mode == Mode.LATIN ? Mode.LATIN : Mode.PINYIN;
        upper = false;
        clear();
        if (board != null) board.home();
    }
    @Override public void onFinishInput() {
        clear();
        consumed.clear();
        super.onFinishInput();
    }

    String title() {
        if (spelling.length() > 0) return spelling + "    " + (words.length == 0 ? "继续拼写" :
                (page + 1) + "/" + ((words.length + PAGE_SIZE - 1) / PAGE_SIZE));
        return (mode == Mode.PINYIN ? "拼音" : mode == Mode.LATIN ? "英文" : "数字 / 符号") +
                "    方向键选键 · A 确认 · B 收起";
    }
    String[] row(int index) {
        if (index == 0) {
            if (words.length == 0) return new String[0];
            int n = Math.min(PAGE_SIZE, words.length - page * PAGE_SIZE);
            String[] keys = new String[n + 2];
            keys[0] = PREV; keys[n + 1] = NEXT;
            System.arraycopy(words, page * PAGE_SIZE, keys, 1, n);
            return keys;
        }
        if (index == 4) return new String[]{LANG, upper ? "小写" : SHIFT,
                mode == Mode.SYMBOL ? "字母" : SYM, SPACE, DEL, DONE, IME};
        String chars;
        if (mode == Mode.SYMBOL) chars = index == 1 ? "1234567890" : index == 2 ? "，。！？、：；@#" : ".-_+/()'&";
        else chars = index == 1 ? "qwertyuiop" : index == 2 ? "asdfghjkl" : "zxcvbnm";
        if (mode == Mode.LATIN && upper) chars = chars.toUpperCase(Locale.ROOT);
        String[] keys = new String[chars.length()];
        for (int i=0; i<keys.length; i++) keys[i]=String.valueOf(chars.charAt(i));
        return keys;
    }
    private void refresh() {
        if (board != null) board.changed();
    }
    private void clear() {
        spelling.setLength(0);
        words = new String[0];
        matchLength = 0;
        page = 0;
        refresh();
    }
    private void update() {
        page = 0;
        words = new String[0];
        // 词组未收录时，先给出已拼完的最长音节或词组，选中后继续处理余下的拼音。
        for (matchLength=spelling.length(); matchLength>0; matchLength--) {
            words = dictionary.lookup(spelling.substring(0, matchLength));
            if (words.length > 0) break;
        }
        refresh();
    }
    private void text(String value) {
        InputConnection ic = getCurrentInputConnection();
        if (ic != null) ic.commitText(value, 1);
    }
    private void select(String word) {
        text(word);
        spelling.delete(0, matchLength);
        update();
    }
    private void letter(char ch) {
        if (mode == Mode.PINYIN && ch >= 'a' && ch <= 'z') {
            if (spelling.length() < 48) { spelling.append(ch); update(); }
        } else text(String.valueOf(ch));
    }
    private void erase() {
        if (spelling.length() > 0) {
            spelling.deleteCharAt(spelling.length() - 1); update(); return;
        }
        InputConnection ic=getCurrentInputConnection();
        if (ic == null) return;
        CharSequence selection=ic.getSelectedText(0);
        if (selection != null && selection.length() > 0) { ic.commitText("",1); return; }
        if (!ic.deleteSurroundingTextInCodePoints(1,0)) ic.deleteSurroundingText(1,0);
    }
    private void nextPage(int direction) {
        int target = page + direction;
        if (target >= 0 && target * PAGE_SIZE < words.length) { page=target; refresh(); }
    }
    private void finishText() {
        if (spelling.length() > 0) {
            if (words.length > 0) select(words[page*PAGE_SIZE]);
            else { text(spelling.toString()); clear(); }
            return;
        }
        sendDefaultEditorAction(true);
        requestHideSelf(0);
    }
    void key(int r, int c) {
        String[] keys=row(r);
        if (c<0 || c>=keys.length) return;
        String key=keys[c];
        if (r==0) {
            if (c==0) nextPage(-1);
            else if (c==keys.length-1) nextPage(1);
            else select(key);
            return;
        }
        if (r<4) { letter(key.charAt(0)); return; }
        if (key.equals(LANG)) {
            mode = mode==Mode.PINYIN ? Mode.LATIN : Mode.PINYIN;
            getSharedPreferences("input",MODE_PRIVATE).edit().putBoolean("latin",mode==Mode.LATIN).apply();
            clear();
        } else if (key.equals(SHIFT) || key.equals("小写")) {
            if (mode!=Mode.LATIN) { mode=Mode.LATIN; upper=true; clear(); }
            else upper=!upper;
        } else if (key.equals(SYM) || key.equals("字母")) {
            if (mode==Mode.SYMBOL) mode=previousMode;
            else { previousMode=mode; mode=Mode.SYMBOL; }
            clear();
        } else if (key.equals(SPACE)) {
            if (words.length>0) select(words[page*PAGE_SIZE]);
            else if (spelling.length()>0) { text(spelling.toString()); clear(); }
            else text(" ");
        } else if (key.equals(DEL)) erase();
        else if (key.equals(DONE)) finishText();
        else if (key.equals(IME))
            ((InputMethodManager)getSystemService(Context.INPUT_METHOD_SERVICE)).showInputMethodPicker();
        refresh();
    }
    private boolean handle(int code, KeyEvent event) {
        switch (code) {
            case KeyEvent.KEYCODE_DPAD_LEFT: board.move(-1,0); return true;
            case KeyEvent.KEYCODE_DPAD_RIGHT: board.move(1,0); return true;
            case KeyEvent.KEYCODE_DPAD_UP: board.move(0,-1); return true;
            case KeyEvent.KEYCODE_DPAD_DOWN: board.move(0,1); return true;
            case KeyEvent.KEYCODE_DPAD_CENTER: case KeyEvent.KEYCODE_BUTTON_A:
                if (event.getRepeatCount()==0) board.press(); return true;
            case KeyEvent.KEYCODE_BUTTON_B: case KeyEvent.KEYCODE_BACK:
                if (event.getRepeatCount()==0) { if (spelling.length()>0) clear(); else requestHideSelf(0); }
                return true;
            case KeyEvent.KEYCODE_BUTTON_X:
                if (event.getRepeatCount()==0 && words.length>0) select(words[page*PAGE_SIZE]); return true;
            case KeyEvent.KEYCODE_BUTTON_Y: case KeyEvent.KEYCODE_DEL: erase(); return true;
            case KeyEvent.KEYCODE_BUTTON_L1: nextPage(-1); return true;
            case KeyEvent.KEYCODE_BUTTON_R1: nextPage(1); return true;
            case KeyEvent.KEYCODE_SPACE:
                if (words.length>0) select(words[page*PAGE_SIZE]); else key(4,3); return true;
            case KeyEvent.KEYCODE_ENTER: finishText(); return true;
            default:
                int ch=event.getUnicodeChar();
                if (ch >= 32 && ch < 127 && !event.isCtrlPressed() && !event.isAltPressed()) {
                    letter((char)ch); return true;
                }
                return false;
        }
    }
    @Override public boolean onKeyDown(int code, KeyEvent event) {
        if (board!=null && isInputViewShown() && handle(code,event)) { consumed.add(code); return true; }
        return super.onKeyDown(code,event);
    }
    @Override public boolean onKeyUp(int code, KeyEvent event) {
        if (consumed.remove(code)) return true;
        return super.onKeyUp(code,event);
    }
}
