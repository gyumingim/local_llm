package com.personal.assistant;

import android.os.Bundle;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(BisuSettingsPlugin.class); // 알림·배터리 설정 화면 열기 (super.onCreate 전에 등록)
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
    }
}
