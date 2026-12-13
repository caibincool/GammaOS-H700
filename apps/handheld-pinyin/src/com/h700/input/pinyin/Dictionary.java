package com.h700.input.pinyin;

import android.content.res.AssetFileDescriptor;
import android.content.res.AssetManager;
import java.io.FileInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

final class Dictionary {
    private final ByteBuffer data;
    private final int count;
    private final int records;

    Dictionary(AssetManager assets) throws IOException {
        try (AssetFileDescriptor fd = assets.openFd("pinyin.bin");
             FileInputStream stream = fd.createInputStream()) {
            data = stream.getChannel().map(FileChannel.MapMode.READ_ONLY, fd.getStartOffset(), fd.getLength());
        }
        if (data.remaining() < 12 || data.getInt(0) != 0x48505931) throw new IOException("词库格式错误");
        count = data.getInt(4);
        records = 8 + (count + 1) * 4;
        if (count <= 0 || records < 8 || records > data.limit() || offset(count) != data.limit())
            throw new IOException("词库索引不完整");
    }

    private int offset(int index) { return records + data.getInt(8 + index * 4); }

    String[] lookup(String spelling) {
        int low = 0, high = count;
        while (low < high) {
            int mid = low + (high - low) / 2;
            int start = offset(mid), pos = start, end = offset(mid + 1);
            while (pos < end && pos - start < spelling.length() &&
                    (data.get(pos) & 255) == spelling.charAt(pos - start)) pos++;
            int left = pos == end || data.get(pos) == '\t' ? -1 : data.get(pos) & 255;
            int right = pos - start == spelling.length() ? -1 : spelling.charAt(pos - start);
            if (left == right) {
                ByteBuffer part = data.asReadOnlyBuffer();
                part.position(pos + 1).limit(end);
                return StandardCharsets.UTF_8.decode(part).toString().split(" ");
            }
            if (left < right) low = mid + 1; else high = mid;
        }
        return new String[0];
    }
}
