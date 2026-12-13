"""
Form (formulir isian) untuk komponen RANAH.

Setiap form adalah ModelForm: Django otomatis membuat kolom isian dari
model. `GayaMixin` hanya menambahkan class CSS agar tampil sesuai tema.
"""
from django import forms
from django.db.models import Q
from accounts.models import PERAN_PIC, User

from .models import Agenda, ButirData, Dokumen, LogVerifikasi, TindakLanjut, OPD, JenisData, Subsektor, Komoditas, PencapaianData, PILIHAN_TRIWULAN_PENCAPAIAN,tahun_default

def _is_pic_terbatas(user):
    return bool(user and user.is_authenticated and user.peran == PERAN_PIC and not user.is_superuser)

def input_tanggal():
    """Widget tanggal HTML5 (kalender bawaan browser)."""
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class GayaMixin:
    """Menambahkan class CSS 'input' / 'checkbox' ke semua widget form."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            kelas = "checkbox" if isinstance(field.widget, forms.CheckboxInput) else "input"
            field.widget.attrs["class"] = (field.widget.attrs.get("class", "") + " " + kelas).strip()


# ---------------------------------------------------------------------------
# Komponen 1
# ---------------------------------------------------------------------------
class ButirDataForm(GayaMixin, forms.ModelForm):
    """Form butir data.

    Untuk PIC, kolom `opd`, `pic`, dan `status` disembunyikan: OPD & PIC
    diisi otomatis dari akun PIC (lihat views.MatriksSimpanMixin), sedangkan
    status diatur sistem lewat proses verifikasi.
    """

    class Meta:
        model = ButirData
        fields = [
            "kode", "jenis_data", "sektor", "opd", "pic", "tahun", "triwulan",
            "periode_referensi", "cakupan", "satuan", "batas_waktu",
            "tanggal_diterima", "status", "catatan",
        ]
        widgets = {
            "batas_waktu": input_tanggal(),
            "tanggal_diterima": input_tanggal(),
            "catatan": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Pilihan PIC hanya pengguna ber-peran PIC.
        self.fields["pic"].queryset = User.objects.filter(peran=PERAN_PIC)
        if user is not None and user.peran == PERAN_PIC and not user.is_superuser:
            for nama in ("opd", "pic", "status"):
                self.fields.pop(nama)


# ---------------------------------------------------------------------------
# Komponen 2
# ---------------------------------------------------------------------------
class LogVerifikasiForm(GayaMixin, forms.ModelForm):
    """Form verifikasi oleh Tim Teknis."""

    class Meta:
        model = LogVerifikasi
        fields = ["butir", "tanggal", "lengkap", "periode_sesuai", "cakupan_sesuai", "satuan_sesuai", "catatan_klarifikasi"]
        widgets = {
            "tanggal": input_tanggal(),
            "catatan_klarifikasi": forms.Textarea(attrs={"rows": 4}),
        }


class JawabKlarifikasiForm(GayaMixin, forms.ModelForm):
    """Form sederhana: PIC hanya mengisi jawaban klarifikasi."""

    class Meta:
        model = LogVerifikasi
        fields = ["jawaban_klarifikasi"]
        widgets = {"jawaban_klarifikasi": forms.Textarea(attrs={"rows": 5})}


class OPDModelChoiceField(forms.ModelChoiceField):
    """Menampilkan nama OPD yang jelas pada dropdown."""

    def label_from_instance(self, obj):
        return getattr(obj, "nama_opd", None) or getattr(obj, "nama", str(obj))


class ButirDataForm(GayaMixin, forms.ModelForm):
    opd = OPDModelChoiceField(
        queryset=OPD.objects.all(),
        label="OPD/Instansi",
        required=False,
        empty_label="---------",
    )

    class Meta:
        model = ButirData
        fields = [
            "kode", "jenis_data", "sektor", "opd", "pic", "tahun", "triwulan",
            "periode_referensi", "cakupan", "satuan", "batas_waktu",
            "tanggal_diterima", "status", "catatan",
        ]
        widgets = {
            "batas_waktu": input_tanggal(),
            "tanggal_diterima": input_tanggal(),
            "catatan": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)

        qs_pic = User.objects.filter(peran=PERAN_PIC).select_related("opd")

        # Tentukan OPD terpilih (dari POST, instance.opd, atau instance.pencapaian.opd)
        opd_dipilih = None
        if "opd" in self.data and self.data.get("opd"):
            opd_dipilih = OPD.objects.filter(pk=self.data.get("opd")).first()
        elif self.instance and self.instance.pk:
            if self.instance.opd_id:
                opd_dipilih = OPD.objects.filter(pk=self.instance.opd_id).first()
            elif getattr(self.instance, "pencapaian_id", None) and self.instance.pencapaian.opd_id:
                opd_dipilih = self.instance.pencapaian.opd
                self.fields["opd"].initial = opd_dipilih.pk

        # Saring daftar PIC OPD sesuai OPD yang dipilih (jika nama/singkatan cocok dengan Opd akun)
        if opd_dipilih:
            qs_terfilter = qs_pic.filter(opd=opd_dipilih)
            if qs_terfilter.exists():
                qs_pic = qs_terfilter
            if qs_terfilter.exists():
                qs_pic = qs_terfilter

        self.fields["pic"].queryset = qs_pic

        if user is not None and user.peran == PERAN_PIC and not user.is_superuser:
            for nama in ("opd", "pic", "status"):
                self.fields.pop(nama, None)
# ---------------------------------------------------------------------------
# Komponen 3
# ---------------------------------------------------------------------------
class TindakLanjutForm(GayaMixin, forms.ModelForm):
    """Form lengkap tindak lanjut (Tim Teknis)."""

    class Meta:
        model = TindakLanjut
        fields = ["isu", "tindak_lanjut", "agenda", "opd", "penanggung_jawab", "tahun", "triwulan", "batas_waktu", "status", "catatan"]
        widgets = {
            "batas_waktu": input_tanggal(),
            "tindak_lanjut": forms.Textarea(attrs={"rows": 3}),
            "catatan": forms.Textarea(attrs={"rows": 3}),
        }


class StatusTindakLanjutForm(GayaMixin, forms.ModelForm):
    """Form ringkas untuk PIC: hanya status & catatan perkembangan."""

    class Meta:
        model = TindakLanjut
        fields = ["status", "catatan"]
        widgets = {"catatan": forms.Textarea(attrs={"rows": 4})}


# ---------------------------------------------------------------------------
# Komponen 4
# ---------------------------------------------------------------------------
class AgendaForm(GayaMixin, forms.ModelForm):
    class Meta:
        model = Agenda
        fields = ["judul", "jenis", "tanggal", "jam", "lokasi", "deskripsi", "pengingat_hari"]
        widgets = {
            "tanggal": input_tanggal(),
            "jam": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "deskripsi": forms.Textarea(attrs={"rows": 3}),
        }


# ---------------------------------------------------------------------------
# Komponen 5
# ---------------------------------------------------------------------------
class DokumenForm(GayaMixin, forms.ModelForm):
    class Meta:
        model = Dokumen
        fields = ["judul", "kategori", "berkas", "deskripsi"]
        widgets = {"deskripsi": forms.Textarea(attrs={"rows": 3})}

# ---------------------------------------------------------------------------
# Komponen 7
# ---------------------------------------------------------------------------
OPD_CHOICES = [
    ('', '---------'),
    ('Dinas Pertanian', 'Dinas Pertanian'),
    ('Dinas Perkebunan', 'Dinas Perkebunan'),
    ('Dinas Perikanan', 'Dinas Perikanan'),
    ('KPHL Pasaman Raya', 'KPHL Pasaman Raya'),
    ('Dinas PU', 'Dinas PU'),
]

# Gabungkan semua pilihan jenis data agar valid saat divalidasi oleh Django di backend
ALL_JENIS_DATA_CHOICES = [
    ('', '---------'),
    # Dinas Pertanian
    ('Luas Panen Padi', 'Luas Panen Padi'),
    ('Luas Panen Jagung', 'Luas Panen Jagung'),
    ('Produksi Hortikultura Semusim', 'Produksi Hortikultura Semusim'),
    ('Produksi Hortikultura Tahunan', 'Produksi Hortikultura Tahunan'),
    ('Harga Hortikultura Semusim', 'Harga Hortikultura Semusim'),
    ('Harga Hortikultura Tahunan', 'Harga Hortikultura Tahunan'),
    # Dinas Perkebunan
    ('Produksi Perkebunan Semusim', 'Produksi Perkebunan Semusim'),
    ('Produksi Perkebunan Tahunan', 'Produksi Perkebunan Tahunan'),
    ('Harga Perkebunan Semusim', 'Harga Perkebunan Semusim'),
    ('Harga Perkebunan Tahunan', 'Harga Perkebunan Tahunan'),
    # Dinas Perikanan
    ('Produksi Perikanan Tangkap', 'Produksi Perikanan Tangkap'),
    ('Harga Perikanan Tangkap', 'Harga Perikanan Tangkap'),
    ('Produksi Perikanan Budidaya', 'Produksi Perikanan Budidaya'),
    ('Harga Perikanan Budidaya', 'Harga Perikanan Budidaya'),
    # KPHL Pasaman Raya
    ('Produksi Komoditas Kehutanan', 'Produksi Komoditas Kehutanan'),
    ('Harga Komoditras Kehutanan', 'Harga Komoditras Kehutanan'),
    # Dinas PU
    ('Proyek yang sedang berjalan', 'Proyek yang sedang berjalan'),
    ('Anggaran Proyek Berjalan', 'Anggaran Proyek Berjalan'),
]
class PencapaianDataForm(GayaMixin, forms.ModelForm):
    opd = forms.ModelChoiceField(
        queryset=OPD.objects.all(),
        label="OPD",
        empty_label="---------",
        widget=forms.Select(attrs={"class": "form-control", "id": "id_opd"}),
    )
    jenis_data = forms.ModelChoiceField(
        queryset=JenisData.objects.none(),
        label="Jenis data",
        empty_label="---------",
        widget=forms.Select(attrs={"class": "form-control", "id": "id_jenis_data"}),
    )
    subsektor = forms.ModelChoiceField(
        queryset=Subsektor.objects.none(),
        label="Subsektor",
        required=False,
        empty_label="---------",
        widget=forms.Select(attrs={"class": "form-control", "id": "id_subsektor"}),
    )
    komoditas = forms.ModelChoiceField(
        queryset=Komoditas.objects.none(),
        label="Komoditas",
        required=False,
        empty_label="---------",
        widget=forms.Select(attrs={"class": "form-control", "id": "id_komoditas"}),
    )

    class Meta:
        model = PencapaianData
        fields = ["opd", "jenis_data", "subsektor", "komoditas", "tahun", "triwulan", "nilai"]
        widgets = {
            "tahun": forms.NumberInput(attrs={"class": "form-control", "id": "id_tahun"}),
            "triwulan": forms.Select(attrs={"class": "form-control", "id": "id_triwulan"}),
            "nilai": forms.TextInput(attrs={"class": "form-control", "id": "id_nilai"}),
            "fenomena": forms.Textarea(attrs={
                    "class": "input",
                    "rows": 3,
                    "placeholder": "Penjelasan fenomena / penyebab kenaikan atau penurunan nilai (opsional)...",}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if _is_pic_terbatas(user):
            if user.opd_id:
                self.fields["opd"].queryset = OPD.objects.filter(pk=user.opd_id)
                self.fields["opd"].initial = user.opd_id
                if not self.instance.pk:
                    self.instance.opd_id = user.opd_id
            else:
                self.fields["opd"].queryset = OPD.objects.none()

    def clean(self):
        cleaned_data = super().clean()
        komoditas = cleaned_data.get("komoditas")
        tahun = cleaned_data.get("tahun")
        triwulan = cleaned_data.get("triwulan")

        if komoditas and tahun and triwulan:
            qs = PencapaianData.objects.filter(
                komoditas=komoditas,
                tahun=tahun,
                triwulan=triwulan,
            )
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)

            if qs.exists():
                raise forms.ValidationError(
                    f"Data untuk komoditas '{komoditas.nama_komoditas}' pada Tahun {tahun} ({triwulan}) sudah tersedia di database. "
                    "Silakan ubah data yang sudah ada di menu Daftar Pencapaian Data OPD."
                )
        return cleaned_data            

# ---------------------------------------------------------------------------
# Komponen edit Data Pencapaian
# ---------------------------------------------------------------------------
class EditPencapaianForm(PencapaianDataForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nama_field in ("opd", "jenis_data", "subsektor", "komoditas"):
            if nama_field in self.fields:
                self.fields[nama_field].disabled = True

# ---------------------------------------------------------------------------
# Komponen input OPD, Jenis Data, Subsektor, Komoditas
# ---------------------------------------------------------------------------
class OPDForm(GayaMixin, forms.ModelForm):
    class Meta:
        model = OPD
        fields = ["inisial_opd", "nama_opd"]


class JenisDataForm(GayaMixin, forms.ModelForm):
    class Meta:
        model = JenisData
        fields = ["inisial_jenis_data", "opd", "nama_jenis_data", "satuan"]


class SubsektorForm(GayaMixin, forms.ModelForm):
    class Meta:
        model = Subsektor
        fields = ["inisial_subsektor", "jenis_data", "nama_subsektor"]


class KomoditasForm(GayaMixin, forms.ModelForm):
    class Meta:
        model = Komoditas
        fields = ["inisial_komoditas", "subsektor", "nama_komoditas"]

class KomoditasUploadExcelForm(GayaMixin, forms.Form):
    subsektor = forms.ModelChoiceField(
        queryset=Subsektor.objects.select_related("jenis_data", "jenis_data__opd").all(),
        label="Subsektor",
        empty_label="---------",
        help_text="Pilih subsektor terlebih dahulu untuk mengunduh template atau mengunggah data.",
    )
    berkas_excel = forms.FileField(
        label="File Excel (.xlsx)",
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": ".xlsx"}),
        help_text="Unggah file template Excel (.xlsx) yang sudah diisi daftar komoditas.",
    )

class PencapaianUploadExcelForm(GayaMixin, forms.Form):
    subsektor = forms.ModelChoiceField(
        label="Subsektor",
        queryset=Subsektor.objects.all(),
        widget=forms.Select(attrs={"class": "input", "id": "id_upload_subsektor"}),
    )
    tahun = forms.IntegerField(
        label="Tahun",
        initial=tahun_default,
        widget=forms.NumberInput(attrs={"class": "input", "id": "id_upload_tahun"}),
    )
    triwulan = forms.ChoiceField(
        label="Triwulan",
        choices=PILIHAN_TRIWULAN_PENCAPAIAN,
        widget=forms.Select(attrs={"class": "input", "id": "id_upload_triwulan"}),
    )
    berkas_excel = forms.FileField(
        label="File Excel (.xlsx)",
        widget=forms.ClearableFileInput(attrs={"class": "input", "accept": ".xlsx"}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user and user.is_authenticated and user.peran == PERAN_PIC and not user.is_superuser:
            if user.opd_id:
                self.fields["subsektor"].queryset = Subsektor.objects.filter(jenis_data__opd_id=user.opd_id)
            else:
                self.fields["subsektor"].queryset = Subsektor.objects.none()