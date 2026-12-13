package com.h700.input.pinyin;

import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.MotionEvent;
import android.view.View;

final class Board extends View {
    private final PinyinService ime;
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF rect = new RectF();
    private int row = 1, col = 0;
    Board(PinyinService ime) {
        super(ime);
        this.ime = ime;
        setClickable(true);
        setFocusable(false);
    }
    void home() { row = 1; col = 0; changed(); }
    void changed() {
        if (row == 0 && ime.row(0).length == 0) { row = 1; col = 0; }
        col = Math.min(col, ime.row(row).length - 1);
        setContentDescription(ime.title() + " " + ime.row(row)[col]);
        invalidate();
    }
    void move(int dx, int dy) {
        int n = ime.row(row).length;
        if (dx != 0) col = (col + dx + n) % n;
        if (dy != 0) {
            int next = Math.max(ime.row(0).length == 0 ? 1 : 0, Math.min(4, row + dy));
            int m = ime.row(next).length;
            if (next != row) {
                col = next == 0 ? 1 : Math.min(m-1, (2 * col + 1) * m / (2 * n));
                row = next;
            }
        }
        changed();
    }
    void press() { ime.key(row, col); }
    private float dp(float value) { return value * getResources().getDisplayMetrics().density; }
    private float header() { return dp(23); }
    private float rowHeight() { return (getHeight() - header()) / 5f; }
    @Override protected void onMeasure(int widthSpec, int heightSpec) {
        int desired = Math.round(Math.min(dp(252), getResources().getDisplayMetrics().heightPixels * 0.45f));
        setMeasuredDimension(MeasureSpec.getSize(widthSpec), resolveSize(desired, heightSpec));
    }
    @Override protected void onDraw(Canvas canvas) {
        canvas.drawColor(0xff172027);
        paint.setColor(0xffeef4f6);
        paint.setTextSize(dp(15));
        paint.setTextAlign(Paint.Align.LEFT);
        canvas.drawText(ime.title(), dp(10), (header() - paint.ascent() - paint.descent())/2, paint);
        float height = rowHeight();
        for (int r=0; r<=4; r++) {
            String[] keys = ime.row(r);
            if (keys.length == 0) continue;
            float width = (float)getWidth() / keys.length;
            for (int c=0; c<keys.length; c++) {
                boolean active = row == r && col == c;
                rect.set(c * width + dp(2), header() + height * r + dp(1.5f),
                         (c + 1) * width - dp(2), header() + height * (r + 1) - dp(1.5f));
                paint.setColor(active ? 0xff7de4ce : r == 0 ? 0xff405665 : 0xff304049);
                canvas.drawRoundRect(rect, dp(4), dp(4), paint);
                paint.setColor(active ? 0xff0c2924 : 0xffffffff);
                paint.setTextAlign(Paint.Align.CENTER);
                paint.setTextSize(Math.min(dp(r == 0 || r == 4 ? 18 : 21), height * 0.61f));
                float measured = paint.measureText(keys[c]);
                if (measured > rect.width() - dp(6))
                    paint.setTextSize(paint.getTextSize() * (rect.width() - dp(6)) / measured);
                canvas.drawText(keys[c], rect.centerX(), rect.centerY() - (paint.ascent()+paint.descent())/2, paint);
            }
        }
    }
    @Override public boolean onTouchEvent(MotionEvent e) {
        int rr = (int)Math.floor((e.getY() - header()) / rowHeight());
        if (rr >= 0 && rr <= 4 && ime.row(rr).length > 0) {
            int n = ime.row(rr).length;
            row = rr; col = Math.max(0, Math.min(n - 1, (int)(e.getX() * n / getWidth())));
            changed();
            if (e.getActionMasked() == MotionEvent.ACTION_UP) performClick();
        }
        return true;
    }
    @Override public boolean performClick() { super.performClick(); press(); return true; }
}
