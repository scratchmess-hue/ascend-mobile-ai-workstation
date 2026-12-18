import com.android.apksig.ApkSigner;
import com.android.apksig.ApkVerifier;

import java.io.File;
import java.io.FileInputStream;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.cert.Certificate;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Official Google apksig v1 + v2 + v3 APK Signer & Verifier (Android 8-16 / Play Store compliant).
 */
public class ApkSignAndVerify {
    public static void main(String[] args) throws Exception {
        if (args.length < 5) {
            System.err.println("Usage: ApkSignAndVerify <unsigned.apk> <signed.apk> <keystore.jks> <storepass> <alias>");
            System.exit(1);
        }
        File inApk = new File(args[0]);
        File outApk = new File(args[1]);
        File ksFile = new File(args[2]);
        char[] pass = args[3].toCharArray();
        String alias = args[4];

        KeyStore ks = KeyStore.getInstance("PKCS12");
        try (FileInputStream fis = new FileInputStream(ksFile)) {
            ks.load(fis, pass);
        }
        PrivateKey key = (PrivateKey) ks.getKey(alias, pass);
        Certificate[] chain = ks.getCertificateChain(alias);
        List<X509Certificate> certs = new ArrayList<>();
        for (Certificate c : chain) certs.add((X509Certificate) c);

        ApkSigner.SignerConfig sc = new ApkSigner.SignerConfig.Builder(alias, key, certs).build();
        ApkSigner signer = new ApkSigner.Builder(Collections.singletonList(sc))
                .setInputApk(inApk)
                .setOutputApk(outApk)
                .setMinSdkVersion(26)
                .setV1SigningEnabled(true)
                .setV2SigningEnabled(true)
                .setV3SigningEnabled(true)
                .build();
        signer.sign();

        ApkVerifier verifier = new ApkVerifier.Builder(outApk).setMinCheckedPlatformVersion(26).build();
        ApkVerifier.Result res = verifier.verify();
        System.out.println("VERIFIED=" + res.isVerified()
                + " V1=" + res.isVerifiedUsingV1Scheme()
                + " V2=" + res.isVerifiedUsingV2Scheme()
                + " V3=" + res.isVerifiedUsingV3Scheme()
                + " ERRORS=" + res.getErrors().size()
                + " WARNINGS=" + res.getWarnings().size());
        if (!res.isVerified() || !res.getErrors().isEmpty()) {
            for (ApkVerifier.IssueWithParams err : res.getErrors()) {
                System.err.println("VERIFY ERROR: " + err);
            }
            System.exit(2);
        }
    }
}
