// Build de nível superior: apenas declara os plugins (aplicados nos módulos).
plugins {
    alias(libs.plugins.android.application) apply false
    // AGP 9 já compila Kotlin (Kotlin embutido). Declarar o KGP aqui, sem aplicar,
    // só fixa a versão 2.3.x no classpath de build no lugar da 2.2.10 trazida pelo AGP.
    alias(libs.plugins.kotlin.android) apply false
}
