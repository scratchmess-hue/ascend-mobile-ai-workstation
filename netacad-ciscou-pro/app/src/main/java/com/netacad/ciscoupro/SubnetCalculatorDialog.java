package com.netacad.ciscoupro;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Typeface;
import android.util.TypedValue;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * Built-in IPv4 CIDR / Subnetting Calculator & Cisco IOS Cheat Sheet for NetAcad & Cisco U labs.
 */
public final class SubnetCalculatorDialog {

    private SubnetCalculatorDialog() {}

    public static void show(Activity activity) {
        LinearLayout layout = new LinearLayout(activity);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = Math.round(14 * activity.getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad, pad, pad);

        EditText input = new EditText(activity);
        input.setHint("e.g. 192.168.10.42/26");
        input.setText("192.168.10.42/26");
        input.setSingleLine(true);
        layout.addView(input);

        TextView result = new TextView(activity);
        result.setTypeface(Typeface.MONOSPACE);
        result.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        result.setPadding(0, pad / 2, 0, 0);
        result.setText(computeCidr("192.168.10.42/26"));
        layout.addView(result);

        Button calcBtn = new Button(activity);
        calcBtn.setText("Calculate Subnet");
        calcBtn.setOnClickListener(v -> result.setText(computeCidr(input.getText().toString())));
        layout.addView(calcBtn);

        new AlertDialog.Builder(activity)
                .setTitle("IPv4 CIDR & Subnet Calculator")
                .setView(layout)
                .setNegativeButton("Close", null)
                .show();
    }

    public static String computeCidr(String raw) {
        try {
            String[] parts = raw.trim().split("/");
            if (parts.length != 2) return "Invalid CIDR. Use format a.b.c.d/prefix";
            int prefix = Integer.parseInt(parts[1].trim());
            if (prefix < 0 || prefix > 32) return "Prefix must be 0..32";

            String[] octs = parts[0].trim().split("\\.");
            if (octs.length != 4) return "Invalid IPv4 address";
            long ip = 0;
            for (int i = 0; i < 4; i++) {
                int o = Integer.parseInt(octs[i]);
                if (o < 0 || o > 255) return "Octet out of range";
                ip = (ip << 8) | o;
            }
            long mask = prefix == 0 ? 0L : (0xFFFFFFFFL << (32 - prefix)) & 0xFFFFFFFFL;
            long wildcard = (~mask) & 0xFFFFFFFFL;
            long net = ip & mask;
            long bcast = net | wildcard;
            long totalAddrs = 1L << (32 - prefix);
            long usable = prefix >= 31 ? (prefix == 32 ? 1 : 2) : Math.max(0, totalAddrs - 2);
            long firstHost = prefix >= 31 ? net : net + 1;
            long lastHost = prefix >= 31 ? bcast : bcast - 1;

            return "Network:   " + fmtIp(net) + "/" + prefix + "\n"
                    + "Mask:      " + fmtIp(mask) + "\n"
                    + "Wildcard:  " + fmtIp(wildcard) + "\n"
                    + "First IP:  " + fmtIp(firstHost) + "\n"
                    + "Last IP:   " + fmtIp(lastHost) + "\n"
                    + "Broadcast: " + fmtIp(bcast) + "\n"
                    + "Usable:    " + usable + " host(s)";
        } catch (Exception e) {
            return "Invalid CIDR input";
        }
    }

    private static String fmtIp(long v) {
        return ((v >> 24) & 255) + "." + ((v >> 16) & 255) + "." + ((v >> 8) & 255) + "." + (v & 255);
    }
}
