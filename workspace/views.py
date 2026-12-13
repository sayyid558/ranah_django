"""
View (logika halaman) RANAH.

Struktur berkas (dibaca dari atas ke bawah):

  A. Kelas dasar generik  -> KomponenMixin, DaftarView, TambahView, UbahView, HapusView
  B. Dashboard
  C. Komponen 1  Matriks Kebutuhan Data dan Jadwal
  D. Komponen 2  Log Verifikasi dan Permintaan Ulang
  E. Komponen 3  Matriks Tindak Lanjut Forum
  F. Komponen 4  Kalender Koordinasi dan Pengingat
  G. Komponen 5  Pustaka Dokumen
  H. Komponen 6  Rekap Indikator
  I. Komponen 7-10 Input, Daftar, Edit, Hapus, & Ekspor Pencapaian Data OPD
  K. Master Data (OPD, Jenis Data, Subsektor, Komoditas) + Upload Excel
"""
import calendar
import os
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.text import Truncator
from django.views import View
from django.views.generic import CreateView, DeleteView, FormView, ListView, TemplateView, UpdateView
from django import forms

from accounts.models import PERAN_PIC, User
from accounts.permissions import batasi_opd, boleh, label_hak

from .context_processors import KOMPONEN
from .forms import (
    AgendaForm, ButirDataForm, DokumenForm, EditPencapaianForm,
    JawabKlarifikasiForm, JenisDataForm, KomoditasForm,
    KomoditasUploadExcelForm, LogVerifikasiForm, OPDForm,
    PencapaianDataForm, PencapaianUploadExcelForm,
    StatusTindakLanjutForm, SubsektorForm, TindakLanjutForm,
)
from .indikator import DAFTAR_INDIKATOR, hitung_triwulan, rekap_tahunan
from .models import (
    PILIHAN_KATEGORI_DOKUMEN, PILIHAN_STATUS_DATA, PILIHAN_STATUS_TL,
    STATUS_BELUM, STATUS_TERVERIFIKASI, TL_SELESAI,
    Agenda, ButirData, Dokumen, JenisData, Komoditas, LogVerifikasi,
    OPD, PencapaianData, Subsektor, TargetIndikator, TindakLanjut,
    tahun_default, triwulan_sekarang,
)


def _is_pic_terbatas(user):
    """True jika pengguna login ber-peran PIC OPD (bukan superuser)."""
    return bool(user and user.is_authenticated and user.peran == PERAN_PIC and not user.is_superuser)


# ===========================================================================
# A. KELAS DASAR GENERIK
# ===========================================================================
class KomponenMixin(LoginRequiredMixin):
    """Dasar semua halaman komponen."""

    komponen = ""
    prefix = ""
    judul = ""
    url_sukses = None

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update({"judul": self.judul, "komponen": self.komponen, "prefix": self.prefix, "aktif": self.komponen})
        return ctx

    def get_success_url(self):
        return reverse(self.url_sukses or f"{self.prefix}_daftar")


class PesanMixin:
    """Menampilkan pesan sukses (toast) setelah form berhasil diproses."""

    pesan_sukses = "Data berhasil disimpan."

    def form_valid(self, form):
        respons = super().form_valid(form)
        messages.success(self.request, self.pesan_sukses)
        return respons


class FormUserMixin:
    """Meneruskan `user` ke form (dipakai ButirDataForm)."""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs


class DaftarView(KomponenMixin, ListView):
    """Halaman tabel generik dengan pencarian, filter, dan paginasi."""

    template_name = "crud/daftar.html"
    paginate_by = 25
    per_page_opsi = [25, 50, 75, 100]
    kolom = []
    cari = []
    filter_status = None
    filter_waktu = False
    relasi = ()
    jalur_opd = "opd"
    aksi_baris = ()

    def get_paginate_by(self, queryset):
        val = self.request.GET.get("per_page", "")
        if val.isdigit() and int(val) in self.per_page_opsi:
            return int(val)
        return self.paginate_by

    def get_queryset(self):
        qs = super().get_queryset()
        if self.relasi:
            qs = qs.select_related(*self.relasi)
        if self.jalur_opd:
            qs = batasi_opd(self.request.user, qs, self.jalur_opd)

        get = self.request.GET
        q = get.get("q", "").strip()
        if q and self.cari:
            kondisi = Q()
            for field in self.cari:
                kondisi |= Q(**{f"{field}__icontains": q})
            qs = qs.filter(kondisi)

        status = get.get("status", "")
        if status and self.filter_status:
            qs = qs.filter(**{self.filter_status[0]: status})

        if self.filter_waktu:
            if get.get("tahun", "").isdigit():
                qs = qs.filter(tahun=int(get["tahun"]))
            if get.get("triwulan", "").isdigit():
                qs = qs.filter(triwulan=int(get["triwulan"]))
        return qs

    @staticmethod
    def _ambil(obj, jalur):
        """Menelusuri 'relasi.atribut' secara berantai; None bila ada yang kosong."""
        nilai = obj
        for bagian in jalur.split("."):
            if nilai is None:
                return None
            nilai = getattr(nilai, bagian, None)
            if callable(nilai):
                nilai = nilai()
        return nilai

    def _sel(self, obj, kolom):
        jalur = kolom[1]
        tipe = kolom[2] if len(kolom) > 2 else "teks"
        nilai = self._ambil(obj, jalur)
        teks = nilai
        tampil = getattr(obj, f"get_{jalur}_display", None) if "." not in jalur else None
        if tampil:
            teks = tampil()
        if isinstance(teks, bool):
            teks = "Ya" if teks else "Tidak"
        if teks in (None, ""):
            teks = "–"
        elif isinstance(teks, str):
            teks = Truncator(teks).chars(90)
        return {"teks": teks, "tipe": tipe, "kunci": str(nilai)}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        baris = []
        for obj in ctx["object_list"]:
            tambahan = []
            for label, nama_url, aksi, ikon in self.aksi_baris:
                if boleh(user, self.komponen, aksi, obj):
                    tambahan.append({
                        "label": label,
                        "url": reverse(nama_url, args=[obj.pk]),
                        "ikon": ikon,
                    })
            baris.append({
                "obj": obj,
                "sel": [self._sel(obj, k) for k in self.kolom],
                "ubah": boleh(user, self.komponen, "ubah", obj),
                "hapus": boleh(user, self.komponen, "hapus", obj),
                "tambahan": tambahan,
            })

        qs_tanpa_halaman = self.request.GET.copy()
        qs_tanpa_halaman.pop("page", None)
        query_string = qs_tanpa_halaman.urlencode()
        tahun = tahun_default()

        ctx.update({
            "kepala": [k[0] for k in self.kolom],
            "baris": baris,
            "bisa_tambah": boleh(user, self.komponen, "tambah"),
            "filter_status": self.filter_status[1] if self.filter_status else None,
            "filter_waktu": self.filter_waktu,
            "tahun_opsi": range(tahun - 2, tahun + 3),
            "q": self.request.GET.get("q", ""),
            "status_dipilih": self.request.GET.get("status", ""),
            "tahun_dipilih": self.request.GET.get("tahun", ""),
            "triwulan_dipilih": self.request.GET.get("triwulan", ""),
            "qs": query_string,
            "query_params": query_string,
            "per_page": self.get_paginate_by(self.object_list),
            "per_page_opsi": self.per_page_opsi,
            "dibatasi": user.peran == PERAN_PIC and not user.is_superuser and self.jalur_opd,
            "tanpa_opd": user.peran == PERAN_PIC and not user.opd_id,
        })
        return ctx

class TambahView(PesanMixin, KomponenMixin, CreateView):
    """Halaman tambah data generik (cek izin 'tambah')."""

    template_name = "crud/form.html"
    pesan_sukses = "Data baru berhasil ditambahkan."

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not boleh(request.user, self.komponen, "tambah"):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update({"aksi_label": "Tambah", "batal_url": self.get_success_url()})
        return ctx


class UbahView(PesanMixin, KomponenMixin, UpdateView):
    """Halaman ubah data generik (cek izin per-objek)."""

    template_name = "crud/form.html"
    aksi_ubah = "ubah"
    jalur_opd = "opd"
    pesan_sukses = "Perubahan berhasil disimpan."

    def get_queryset(self):
        qs = super().get_queryset()
        if self.jalur_opd:
            qs = batasi_opd(self.request.user, qs, self.jalur_opd)
        return qs

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        if not boleh(self.request.user, self.komponen, self.aksi_ubah, obj):
            raise PermissionDenied
        return obj

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update({"aksi_label": "Ubah", "batal_url": self.get_success_url()})
        return ctx


class HapusView(PesanMixin, KomponenMixin, DeleteView):
    """Halaman konfirmasi hapus generik."""

    template_name = "crud/hapus.html"
    jalur_opd = "opd"
    pesan_sukses = "Data berhasil dihapus."

    def get_queryset(self):
        qs = super().get_queryset()
        if self.jalur_opd:
            qs = batasi_opd(self.request.user, qs, self.jalur_opd)
        return qs

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        if not boleh(self.request.user, self.komponen, "hapus", obj):
            raise PermissionDenied
        return obj

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update({"aksi_label": "Hapus", "batal_url": self.get_success_url()})
        return ctx


# ===========================================================================
# B. DASHBOARD
# ===========================================================================
class DashboardView(LoginRequiredMixin, TemplateView):
    """Beranda: ringkasan angka penting + 6 kartu komponen dengan filter Tahun & Triwulan."""

    template_name = "workspace/dashboard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        hari = timezone.localdate()
        tahun_skrg, tw_skrg = tahun_default(), triwulan_sekarang()
        tw_skrg_label = {1: "TW I", 2: "TW II", 3: "TW III", 4: "TW IV"}.get(tw_skrg, "TW I")

        # 1. Baca parameter filter Tahun & Triwulan dari GET (default: tampilkan semua periode jika kosong)
        tahun_param = self.request.GET.get("tahun", "").strip()
        tw_param = self.request.GET.get("triwulan", "").strip().upper()

        tahun_filter = int(tahun_param) if tahun_param.isdigit() else None
        tw_filter = tw_param if tw_param in {"TW I", "TW II", "TW III", "TW IV"} else ""

        # Daftar tahun tersedia di database (digabung dengan tahun berjalan)
        daftar_tahun_db = set(PencapaianData.objects.values_list("tahun", flat=True).distinct())
        daftar_tahun_db.add(tahun_skrg)
        pilihan_tahun = sorted(daftar_tahun_db, reverse=True)
        pilihan_triwulan = [
            ("TW I", "Triwulan I (TW I)"),
            ("TW II", "Triwulan II (TW II)"),
            ("TW III", "Triwulan III (TW III)"),
            ("TW IV", "Triwulan IV (TW IV)"),
        ]

        # 2. Master Komoditas (Komponen 1 - Matriks)
        qs_komoditas = Komoditas.objects.select_related(
            "subsektor", "subsektor__jenis_data", "subsektor__jenis_data__opd"
        )
        if _is_pic_terbatas(user):
            qs_komoditas = (
                qs_komoditas.filter(subsektor__jenis_data__opd_id=user.opd_id)
                if user.opd_id
                else qs_komoditas.none()
            )
        total_komoditas = qs_komoditas.count()

        # 3. Data Pencapaian OPD & Verifikasi (Komponen 2) sesuai filter periode
        qs_pencapaian = batasi_opd(user, PencapaianData.objects.all(), "opd")
        if tahun_filter:
            qs_pencapaian = qs_pencapaian.filter(tahun=tahun_filter)
        if tw_filter:
            qs_pencapaian = qs_pencapaian.filter(triwulan__iexact=tw_filter)

        total_input = qs_pencapaian.count()
        terverifikasi = qs_pencapaian.filter(verifikasi="diterima").count()
        menunggu_verif = qs_pencapaian.filter(
            Q(verifikasi="menunggu") | Q(verifikasi="") | Q(verifikasi__isnull=True)
        ).count()
        perlu_perbaikan = qs_pencapaian.filter(verifikasi__in=["perbaikan", "ditolak"]).count()

        # Label keterangan periode aktif
        if tahun_filter and tw_filter:
            label_periode = f"{tw_filter} · {tahun_filter}"
        elif tahun_filter:
            label_periode = f"Tahun {tahun_filter} (Semua TW)"
        elif tw_filter:
            label_periode = f"{tw_filter} (Semua Tahun)"
        else:
            label_periode = "Semua Tahun & Triwulan"

        # 4. Tindak Lanjut & Agenda (Komponen 3 & 4)
        tl = batasi_opd(user, TindakLanjut.objects.all(), "opd")
        tl_terbuka = tl.exclude(status=TL_SELESAI).count()
        agenda_mendatang = Agenda.objects.filter(tanggal__gte=hari).order_by("tanggal", "jam")[:5]

        statistik = [
            {
                "label": "Kebutuhan komoditas",
                "nilai": total_komoditas,
                "catatan": f"{total_input} data diinput ({label_periode})",
                "url": "matriks_daftar",
            },
            {
                "label": "Terverifikasi",
                "nilai": terverifikasi,
                "catatan": f"lolos pemeriksaan ({label_periode})",
                "url": "verifikasi_daftar",
            },
            {
                "label": "Menunggu verifikasi",
                "nilai": menunggu_verif,
                "catatan": f"{perlu_perbaikan} perlu perbaikan/ditolak",
                "url": "verifikasi_daftar",
            },
            {
                "label": "Tindak lanjut terbuka",
                "nilai": tl_terbuka,
                "catatan": "belum selesai",
                "url": "tindaklanjut_daftar",
            },
        ]

        info = {
            "matriks": f"{total_komoditas} komoditas terdaftar",
            "verifikasi": f"{menunggu_verif} menunggu · {perlu_perbaikan} perbaikan",
            "tindaklanjut": f"{tl_terbuka} tindak lanjut terbuka",
            "kalender": f"{Agenda.objects.filter(tanggal__gte=hari).count()} agenda mendatang",
            "pustaka": f"{Dokumen.objects.count()} dokumen",
            "indikator": "H1-H3 dan P1-P3",
        }
        kartu = [
            {
                "kunci": k,
                "nomor": n,
                "judul": j,
                "url": u,
                "ikon": i,
                "deskripsi": d,
                "hak": label_hak(user, k),
                "info": info[k],
            }
            for k, n, j, u, i, d in KOMPONEN
        ]

        nama_sapaan = (
            getattr(user, "nama_tampil", "")
            or getattr(user, "nama_lengkap", "")
            or user.get_full_name()
            or user.username
        )

        # Tahun & angka triwulan untuk tabel Rekap Indikator di bawah
        tahun_indikator = tahun_filter or tahun_skrg
        tw_indikator = {"TW I": 1, "TW II": 2, "TW III": 3, "TW IV": 4}.get(tw_filter, tw_skrg)

        ctx.update({
            "aktif": "dashboard",
            "nama_sapaan": nama_sapaan,
            "tahun": tahun_indikator,
            "triwulan": tw_indikator,
            "tw_label": tw_skrg_label,
            "tahun_filter": tahun_filter,
            "tw_filter": tw_filter,
            "label_periode": label_periode,
            "pilihan_tahun": pilihan_tahun,
            "pilihan_triwulan": pilihan_triwulan,
            "statistik": statistik,
            "kartu": kartu,
            "agenda_mendatang": agenda_mendatang,
            "pencapaian_terbaru": qs_pencapaian.select_related(
                "opd", "jenis_data", "komoditas", "diinput_oleh"
            ).order_by("-diubah", "-dibuat")[:6],
            "indikator": hitung_triwulan(tahun_indikator, tw_indikator),
        })
        return ctx
        

        

        


# ===========================================================================
# C. KOMPONEN 1 - MATRIKS KEBUTUHAN DATA DAN JADWAL
# ===========================================================================
MAP_TW_PENCAPAIAN = {"TW I": 1, "TW II": 2, "TW III": 3, "TW IV": 4}


def sinkron_butir_dari_pencapaian():
    """Menyinkronkan data dari PencapaianData ke ButirData (Matriks)."""
    pic_per_opd = {}
    for u in User.objects.filter(peran=PERAN_PIC, opd__isnull=False).select_related("opd").order_by("id"):
        if u.opd_id not in pic_per_opd:
            pic_per_opd[u.opd_id] = u

    for p in PencapaianData.objects.select_related("opd", "jenis_data", "subsektor", "komoditas", "diinput_oleh").all():
        tw_int = MAP_TW_PENCAPAIAN.get(str(p.triwulan).strip().upper(), triwulan_sekarang())
        nama_jd = p.jenis_data.nama_jenis_data if p.jenis_data else ""
        nama_sub = p.subsektor.nama_subsektor if p.subsektor else ""
        satuan_jd = p.jenis_data.satuan if p.jenis_data and p.jenis_data.satuan else ""

        pic_dinas = pic_per_opd.get(p.opd_id)
        if not pic_dinas and p.diinput_oleh and p.diinput_oleh.peran == PERAN_PIC:
            pic_dinas = p.diinput_oleh

        butir, created = ButirData.objects.get_or_create(
            pencapaian=p,
            defaults={
                "kode": None,
                "jenis_data": nama_jd,
                "sektor": nama_sub,
                "opd": p.opd,
                "pic": pic_dinas,
                "tahun": p.tahun,
                "triwulan": tw_int,
                "periode_referensi": None,
                "cakupan": None,
                "satuan": satuan_jd,
                "batas_waktu": None,
                "tanggal_diterima": None,
                "status": "",
            },
        )
        if not created:
            butir.jenis_data = nama_jd
            butir.sektor = nama_sub
            butir.satuan = satuan_jd
            butir.tahun = p.tahun
            butir.triwulan = tw_int
            if p.opd_id and butir.opd_id != p.opd_id:
                butir.opd = p.opd
            if pic_dinas and butir.pic_id != pic_dinas.pk:
                butir.pic = pic_dinas
            butir.save(update_fields=["jenis_data", "sektor", "satuan", "tahun", "triwulan", "opd", "pic", "diubah"])


class MatriksCfg:
    komponen = "matriks"
    prefix = "matriks"
    model = Komoditas
    judul = "Matriks Kebutuhan Data dan Jadwal"
    eyebrow = "KOMPONEN 1"
    aktif = "matriks"
    kolom = [
        ("Jenis Data", "subsektor.jenis_data.nama_jenis_data"),
        ("Subsektor", "subsektor.nama_subsektor"),
        ("Komoditas", "nama_komoditas"),
        ("Satuan", "subsektor.jenis_data.satuan"),
        ("Batas Waktu", "batas_waktu"),
        ("OPD", "subsektor.jenis_data.opd.nama_opd"),
        ("PIC", "pic"),
    ]
    cari = [
        "nama_komoditas",
        "subsektor__nama_subsektor",
        "subsektor__jenis_data__nama_jenis_data",
        "subsektor__jenis_data__satuan",
        "subsektor__jenis_data__opd__nama_opd",
    ]


class MatriksSimpanMixin:
    """Untuk PIC: paksa OPD = OPD akun, dan PIC = akun itu sendiri."""

    def form_valid(self, form):
        user = self.request.user
        if user.peran == PERAN_PIC and not user.is_superuser:
            form.instance.opd = user.opd
            if not form.instance.pic_id:
                form.instance.pic = user
        return super().form_valid(form)


class MatriksDaftar(MatriksCfg, DaftarView):
    """Menampilkan Matriks Kebutuhan Data dan Jadwal dari tabel Komoditas menggunakan crud/daftar.html."""
    relasi = ("subsektor", "subsektor__jenis_data", "subsektor__jenis_data__opd", "pic")
    jalur_opd = "subsektor__jenis_data__opd"

    def get_queryset(self):
        qs = super().get_queryset().order_by(
            "subsektor__jenis_data__opd__nama_opd",
            "subsektor__jenis_data__nama_jenis_data",
            "subsektor__nama_subsektor",
            "nama_komoditas",
        )
        get = self.request.GET
        opd_id = get.get("opd", "").strip()
        jenis_id = get.get("jenis_data", "").strip()
        sub_id = get.get("subsektor", "").strip()

        dibatasi = self.request.user.peran == PERAN_PIC and not self.request.user.is_superuser
        if opd_id and not dibatasi:
            qs = qs.filter(subsektor__jenis_data__opd_id=opd_id)
        if jenis_id:
            qs = qs.filter(subsektor__jenis_data_id=jenis_id)
        if sub_id:
            qs = qs.filter(subsektor_id=sub_id)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        # Peta PIC default per OPD (jika kolom pic pada Komoditas masih kosong)
        pic_per_opd = {}
        for u in User.objects.filter(peran=PERAN_PIC, opd__isnull=False).order_by("id"):
            if u.opd_id not in pic_per_opd:
                pic_per_opd[u.opd_id] = (
                    getattr(u, "nama_tampil", "")
                    or getattr(u, "nama_lengkap", "")
                    or u.get_full_name()
                    or u.username
                )

        for item in ctx["baris"]:
            obj = item["obj"]
            sel = item["sel"]
            opd = getattr(getattr(getattr(obj, "subsektor", None), "jenis_data", None), "opd", None)

            # Hilangkan tombol Hapus dan tombol Tambah
            item["hapus"] = False

            # Kolom Batas Waktu (index 4)
            bw_teks = obj.batas_waktu or "tanggal 15 setiap bulan terakhir di triwulannya"
            sel[4] = {"teks": bw_teks, "tipe": "teks", "kunci": bw_teks}

            # Kolom PIC (index 6): pakai PIC khusus komoditas jika sudah diatur, atau PIC default OPD
            if obj.pic:
                pic_teks = (
                    getattr(obj.pic, "nama_tampil", "")
                    or getattr(obj.pic, "nama_lengkap", "")
                    or obj.pic.get_full_name()
                    or obj.pic.username
                )
            else:
                pic_teks = pic_per_opd.get(opd.pk, "–") if opd else "–"
            sel[6] = {"teks": pic_teks, "tipe": "teks", "kunci": pic_teks}

        dibatasi = bool(ctx.get("dibatasi"))
        opd_opsi = OPD.objects.all()
        jenis_opsi = JenisData.objects.all()
        sub_opsi = Subsektor.objects.all()
        if dibatasi and self.request.user.opd_id:
            opd_opsi = opd_opsi.filter(pk=self.request.user.opd_id)
            jenis_opsi = jenis_opsi.filter(opd_id=self.request.user.opd_id)
            sub_opsi = sub_opsi.filter(jenis_data__opd_id=self.request.user.opd_id)

        ctx.update({
            "bisa_tambah": False,
            "opd_opsi": opd_opsi,
            "jenis_data_opsi": jenis_opsi,
            "subsektor_opsi": sub_opsi,
        })
        return ctx


class MatriksEditForm(forms.ModelForm):
    class Meta:
        model = Komoditas
        fields = ["batas_waktu", "pic"]
        widgets = {
            "batas_waktu": forms.TextInput(attrs={
                "class": "input",
                "placeholder": "tanggal 15 setiap bulan terakhir di triwulannya",
            }),
            "pic": forms.Select(attrs={"class": "input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        kom = self.instance
        opd = getattr(getattr(getattr(kom, "subsektor", None), "jenis_data", None), "opd", None)

        # Filter pilihan PIC agar menampilkan akun PIC (utamakan dari OPD terkait)
        qs_pic = User.objects.filter(peran=PERAN_PIC, is_active=True).order_by("username")
        if opd:
            qs_opd = qs_pic.filter(opd=opd)
            if qs_opd.exists():
                qs_pic = qs_opd
        self.fields["pic"].queryset = qs_pic
        self.fields["pic"].required = False
        self.fields["pic"].empty_label = "-- Gunakan PIC default OPD --"


class MatriksUbahView(LoginRequiredMixin, UpdateView):
    """Halaman edit Batas Waktu dan PIC untuk komoditas pada Matriks."""

    model = Komoditas
    form_class = MatriksEditForm
    template_name = "crud/form.html"
    success_url = reverse_lazy("matriks_daftar")

    def dispatch(self, request, *args, **kwargs):
        obj = self.get_object()
        if not boleh(request.user, "matriks", "ubah", obj):
            messages.error(request, "Anda tidak memiliki izin mengubah jadwal/PIC komoditas ini.")
            return redirect("matriks_daftar")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        kom = self.object
        sub = getattr(kom, "subsektor", None)
        jd = getattr(sub, "jenis_data", None)
        opd = getattr(jd, "opd", None)
        ctx.update({
            "aktif": "matriks",
            "eyebrow": "KOMPONEN 1 · MATRIKS KEBUTUHAN DATA",
            "judul": f"Edit Batas Waktu & PIC — {kom.nama_komoditas}",
            "subjudul": f"{jd.nama_jenis_data if jd else '-'} · {sub.nama_subsektor if sub else '-'} · {opd.nama_opd if opd else '-'}",
            "url_batal": reverse("matriks_daftar"),
        })
        return ctx

    def form_valid(self, form):
        if not form.cleaned_data.get("batas_waktu"):
            form.instance.batas_waktu = "tanggal 15 setiap bulan terakhir di triwulannya"
        messages.success(self.request, f"Batas waktu dan PIC untuk {self.object.nama_komoditas} berhasil diperbarui.")
        return super().form_valid(form)


class MatriksTambah(MatriksSimpanMixin, FormUserMixin, MatriksCfg, TambahView):
    form_class = ButirDataForm


class MatriksUbah(MatriksSimpanMixin, FormUserMixin, MatriksCfg, UbahView):
    form_class = ButirDataForm


class MatriksHapus(MatriksCfg, HapusView):
    pass


# ===========================================================================
# D. KOMPONEN 2 - LOG VERIFIKASI DAN PERMINTAAN ULANG
# ===========================================================================
class VerifikasiCfg:
    komponen = "verifikasi"
    prefix = "verifikasi"
    model = PencapaianData
    judul = "Log Verifikasi dan Permintaan Ulang"
    eyebrow = "KOMPONEN 2"
    aktif = "verifikasi"
    kolom = [
        ("Nama OPD", "opd.nama_opd"),
        ("Jenis Data", "jenis_data.nama_jenis_data"),
        ("Subsektor", "subsektor.nama_subsektor"),
        ("Komoditas", "komoditas.nama_komoditas"),
        ("Satuan", "jenis_data.satuan"),
        ("Tahun", "tahun"),
        ("Triwulan", "triwulan"),
        ("Nilai", "nilai"),
        ("Diinput oleh", "diinput_oleh"),
        ("Timestamp", "diubah"),
        ("Verifikasi", "verifikasi", "badge"),
    ]
    cari = [
        "opd__nama_opd",
        "jenis_data__nama_jenis_data",
        "subsektor__nama_subsektor",
        "komoditas__nama_komoditas",
    ]


class VerifikasiSimpanMixin:
    """Mencatat siapa yang melakukan verifikasi."""

    def form_valid(self, form):
        form.instance.diverifikasi_oleh = self.request.user
        return super().form_valid(form)


class VerifikasiDaftar(VerifikasiCfg, DaftarView):
    """Menampilkan Log Verifikasi langsung dari tabel PencapaianData."""

    relasi = ("opd", "jenis_data", "subsektor", "komoditas", "diinput_oleh")
    jalur_opd = "opd"
    filter_waktu = True

    def get_queryset(self):
        # Hindari filter angka triwulan bawaan DaftarView karena triwulan PencapaianData berupa string "TW I"-"TW IV"
        self.filter_waktu = False
        qs = super().get_queryset()
        self.filter_waktu = True

        get = self.request.GET
        if get.get("tahun", "").isdigit():
            qs = qs.filter(tahun=int(get["tahun"]))
        tw_map = {"1": "TW I", "2": "TW II", "3": "TW III", "4": "TW IV"}
        tw = get.get("triwulan", "").strip()
        if tw in tw_map:
            qs = qs.filter(triwulan=tw_map[tw])
        elif tw in tw_map.values():
            qs = qs.filter(triwulan=tw)

        return qs.order_by("-diubah", "-dibuat")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        bisa_verifikasi = user.is_superuser or getattr(user, "peran", "") in ("teknis", "admin")

        for item in ctx["baris"]:
            obj = item["obj"]
            sel = item["sel"]

            # Baris mengikuti PencapaianData: sembunyikan Hapus, Edit khusus Tim Teknis
            item["hapus"] = False
            item["ubah"] = bisa_verifikasi

            # Kolom Diinput oleh (index 8)
            penginput = obj.diinput_oleh
            if penginput:
                nama_penginput = (
                    getattr(penginput, "nama_tampil", "")
                    or getattr(penginput, "nama_lengkap", "")
                    or penginput.get_full_name()
                    or penginput.username
                )
            else:
                nama_penginput = "–"
            sel[8] = {"teks": nama_penginput, "tipe": "teks", "kunci": nama_penginput}

            # Kolom Timestamp (index 9) dari field diubah / dibuat pada PencapaianData
            ts = obj.diubah or obj.dibuat
            if ts:
                ts_lokal = timezone.localtime(ts) if timezone.is_aware(ts) else ts
                ts_teks = ts_lokal.strftime("%Y-%m-%d %H:%M:%S")
            else:
                ts_teks = "–"
            sel[9] = {"teks": ts_teks, "tipe": "teks", "kunci": ts_teks}

            # Kolom Verifikasi (index 10)
            status_val = obj.verifikasi or "menunggu"
            label_verif = obj.get_verifikasi_display()
            sel[10] = {"teks": label_verif, "tipe": "badge", "kunci": status_val}

        ctx["bisa_tambah"] = False
        return ctx


class VerifikasiForm(forms.ModelForm):
    butir_data = forms.CharField(
        label="Butir data",
        required=False,
        disabled=True,
        widget=forms.TextInput(attrs={
            "class": "input",
            "readonly": "readonly",
            "style": "background-color: #f8fafc; font-weight: 500;",
        }),
    )

    class Meta:
        model = PencapaianData
        fields = ["butir_data", "verifikasi", "catatan_verifikasi"]
        widgets = {
            "verifikasi": forms.Select(attrs={"class": "input"}),
            "catatan_verifikasi": forms.Textarea(attrs={
                "class": "input",
                "rows": 3,
                "placeholder": "Catatan verifikasi atau alasan perbaikan/penolakan...",
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        obj = self.instance
        if obj and obj.pk:
            jenis = obj.jenis_data.nama_jenis_data if obj.jenis_data else "-"
            sub = obj.subsektor.nama_subsektor if obj.subsektor else "-"
            kom = obj.komoditas.nama_komoditas if obj.komoditas else "-"
            self.fields["butir_data"].initial = f"{jenis} · {sub} · {kom}"

        # Pilihan status verifikasi untuk Tim Teknis
        self.fields["verifikasi"].label = "Status verifikasi"
        self.fields["verifikasi"].choices = [
            ("perbaikan", "Perlu Perbaikan"),
            ("ditolak", "Ditolak"),
            ("diterima", "Diterima"),
        ]
        if obj and obj.verifikasi == "menunggu":
            self.fields["verifikasi"].choices = [("", "-- Pilih status verifikasi --")] + list(self.fields["verifikasi"].choices)
    
class VerifikasiUbahView(LoginRequiredMixin, UpdateView):
    """Form pengisian status Verifikasi oleh Tim Teknis."""

    model = PencapaianData
    form_class = VerifikasiForm
    template_name = "crud/form.html"
    success_url = reverse_lazy("verifikasi_daftar")

    def dispatch(self, request, *args, **kwargs):
        if not (request.user.is_superuser or getattr(request.user, "peran", "") in ("teknis", "admin")):
            messages.error(request, "Hanya Tim Teknis yang dapat melakukan verifikasi data.")
            return redirect("verifikasi_daftar")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        obj = self.object
        url_kembali = reverse("verifikasi_daftar")
        ctx.update({
            "aktif": "verifikasi",
            "prefix": "verifikasi",
            "eyebrow": "KOMPONEN 2 · VERIFIKASI DATA",
            "judul": f"Verifikasi Data — {obj.komoditas.nama_komoditas if obj.komoditas else '-'}",
            "subjudul": f"{obj.opd.nama_opd} · Tahun {obj.tahun} {obj.triwulan} · Nilai: {obj.nilai}",
            "url_daftar": url_kembali,
            "url_batal": url_kembali,
            "batal_url": url_kembali,
            "kembali": url_kembali,
        })
        return ctx

    def form_valid(self, form):
        form.instance.diverifikasi_oleh = self.request.user
        messages.success(self.request, "Status verifikasi berhasil disimpan.")
        return super().form_valid(form)

class VerifikasiTambah(VerifikasiSimpanMixin, VerifikasiCfg, TambahView):
    form_class = LogVerifikasiForm


class VerifikasiUbah(VerifikasiSimpanMixin, VerifikasiCfg, UbahView):
    form_class = LogVerifikasiForm


class VerifikasiHapus(VerifikasiCfg, HapusView):
    pass


class VerifikasiJawab(VerifikasiCfg, UbahView):
    """PIC menjawab klarifikasi (hanya satu kolom yang bisa diisi)."""

    form_class = JawabKlarifikasiForm
    aksi_ubah = "jawab"
    judul = "Jawab Klarifikasi"
    pesan_sukses = "Jawaban klarifikasi terkirim."

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        log = self.object
        ctx["aksi_label"] = ""
        ctx["konteks"] = [
            ("Butir data", str(log.butir)),
            ("OPD/Instansi", str(log.butir.opd)),
            ("Tanggal verifikasi", log.tanggal),
            ("Hasil pemeriksaan", log.get_hasil_display()),
            ("Catatan klarifikasi", log.catatan_klarifikasi or "–"),
        ]
        return ctx


# ===========================================================================
# E. KOMPONEN 3 - MATRIKS TINDAK LANJUT FORUM
# ===========================================================================
class TindakLanjutCfg:
    komponen = "tindaklanjut"
    prefix = "tindaklanjut"
    model = TindakLanjut
    judul = "Matriks Tindak Lanjut Forum"


class TindakLanjutDaftar(TindakLanjutCfg, DaftarView):
    cari = ["isu", "tindak_lanjut", "opd__nama_opd", "opd__inisial_opd", "penanggung_jawab__username", "penanggung_jawab__first_name"]
    filter_status = ("status", PILIHAN_STATUS_TL)
    filter_waktu = True
    relasi = ("opd", "penanggung_jawab")
    kolom = [
        ("Isu / temuan", "isu"), ("Tindak lanjut", "tindak_lanjut"),
        ("OPD/Instansi", "opd.nama_opd"), ("Penanggung jawab", "penanggung_jawab.nama_tampil"),
        ("Batas waktu", "batas_waktu"), ("Status", "status", "badge"),
    ]
    aksi_baris = [("Perbarui status", "tindaklanjut_status", "perbarui_status", "ubah")]


class TindakLanjutTambah(TindakLanjutCfg, TambahView):
    form_class = TindakLanjutForm


class TindakLanjutUbah(TindakLanjutCfg, UbahView):
    form_class = TindakLanjutForm


class TindakLanjutHapus(TindakLanjutCfg, HapusView):
    pass


class TindakLanjutStatus(TindakLanjutCfg, UbahView):
    """PIC memperbarui status tindak lanjut OPD-nya."""

    form_class = StatusTindakLanjutForm
    aksi_ubah = "perbarui_status"
    judul = "Perbarui Status Tindak Lanjut"
    pesan_sukses = "Status tindak lanjut diperbarui."

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        tl = self.object
        ctx["aksi_label"] = ""
        ctx["konteks"] = [
            ("Isu / temuan", tl.isu),
            ("Tindak lanjut", tl.tindak_lanjut),
            ("Batas waktu", tl.batas_waktu),
        ]
        return ctx


# ===========================================================================
# F. KOMPONEN 4 - KALENDER KOORDINASI DAN PENGINGAT
# ===========================================================================
NAMA_BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
              "Agustus", "September", "Oktober", "November", "Desember"]
NAMA_HARI = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]


class KalenderView(KomponenMixin, TemplateView):
    """Kalender bulanan: agenda + jumlah batas waktu data tiap tanggal."""

    komponen = "kalender"
    prefix = "agenda"
    judul = "Kalender Koordinasi dan Pengingat"
    template_name = "workspace/kalender.html"

    def _awal_bulan(self) -> date:
        try:
            tahun, bulan = self.request.GET.get("bulan", "").split("-")
            return date(int(tahun), int(bulan), 1)
        except ValueError:
            return timezone.localdate().replace(day=1)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        hari = timezone.localdate()
        awal = self._awal_bulan()

        minggu = calendar.Calendar(firstweekday=0).monthdatescalendar(awal.year, awal.month)
        mulai, akhir = minggu[0][0], minggu[-1][-1]

        peristiwa = defaultdict(list)
        for a in Agenda.objects.filter(tanggal__range=(mulai, akhir)):
            peristiwa[a.tanggal].append({"judul": a.judul, "jenis": a.jenis, "jam": a.jam, "pk": a.pk})
        batas = (
            batasi_opd(user, ButirData.objects.filter(batas_waktu__range=(mulai, akhir)), "opd")
            .values("batas_waktu").annotate(n=Count("id")).order_by()
        )
        for r in batas:
            peristiwa[r["batas_waktu"]].append({"judul": f"{r['n']} batas data", "jenis": "batas", "jam": None, "pk": None})

        grid = [
            [{"tanggal": d, "bulan_ini": d.month == awal.month, "hari_ini": d == hari, "acara": peristiwa.get(d, [])} for d in pekan]
            for pekan in minggu
        ]
        sebelum = (awal - timedelta(days=1)).replace(day=1)
        sesudah = (awal + timedelta(days=32)).replace(day=1)

        ctx.update({
            "grid": grid,
            "nama_hari": NAMA_HARI,
            "judul_bulan": f"{NAMA_BULAN[awal.month - 1]} {awal.year}",
            "bulan_sebelum": sebelum.strftime("%Y-%m"),
            "bulan_sesudah": sesudah.strftime("%Y-%m"),
            "agenda_bulan": Agenda.objects.filter(tanggal__year=awal.year, tanggal__month=awal.month),
            "bisa_tambah": boleh(user, "kalender", "tambah"),
            "bisa_ubah": boleh(user, "kalender", "ubah"),
        })
        return ctx


class AgendaCfg:
    komponen = "kalender"
    prefix = "agenda"
    model = Agenda
    judul = "Agenda"
    url_sukses = "kalender"
    jalur_opd = None


class AgendaSimpanMixin:
    def form_valid(self, form):
        if not form.instance.pk:
            form.instance.dibuat_oleh = self.request.user
        return super().form_valid(form)


class AgendaTambah(AgendaSimpanMixin, AgendaCfg, TambahView):
    form_class = AgendaForm

    def get_initial(self):
        initial = super().get_initial()
        try:
            initial["tanggal"] = date.fromisoformat(self.request.GET.get("tanggal", ""))
        except ValueError:
            pass
        return initial


class AgendaUbah(AgendaSimpanMixin, AgendaCfg, UbahView):
    form_class = AgendaForm


class AgendaHapus(AgendaCfg, HapusView):
    pass


# ===========================================================================
# G. KOMPONEN 5 - PUSTAKA DOKUMEN
# ===========================================================================
class PustakaView(KomponenMixin, ListView):
    """Galeri kartu dokumen dengan filter kategori dan pencarian."""

    komponen = "pustaka"
    prefix = "pustaka"
    judul = "Pustaka Dokumen"
    model = Dokumen
    template_name = "workspace/pustaka.html"
    paginate_by = 12

    def get_queryset(self):
        qs = super().get_queryset().select_related("diunggah_oleh")
        kategori = self.request.GET.get("kategori", "")
        if kategori:
            qs = qs.filter(kategori=kategori)
        q = self.request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(Q(judul__icontains=q) | Q(deskripsi__icontains=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        jumlah = dict(Dokumen.objects.values_list("kategori").annotate(n=Count("id")).order_by())
        qs = self.request.GET.copy()
        qs.pop("page", None)
        ctx.update({
            "kategori_opsi": [(kode, nama, jumlah.get(kode, 0)) for kode, nama in PILIHAN_KATEGORI_DOKUMEN],
            "kategori_dipilih": self.request.GET.get("kategori", ""),
            "q": self.request.GET.get("q", ""),
            "total": sum(jumlah.values()),
            "bisa_tambah": boleh(self.request.user, "pustaka", "tambah"),
            "bisa_ubah": boleh(self.request.user, "pustaka", "ubah"),
            "qs": qs.urlencode(),
        })
        return ctx


class PustakaCfg:
    komponen = "pustaka"
    prefix = "pustaka"
    model = Dokumen
    judul = "Dokumen"
    url_sukses = "pustaka"
    jalur_opd = None


class PustakaSimpanMixin:
    def form_valid(self, form):
        if not form.instance.pk:
            form.instance.diunggah_oleh = self.request.user
        return super().form_valid(form)


class PustakaTambah(PustakaSimpanMixin, PustakaCfg, TambahView):
    form_class = DokumenForm
    pesan_sukses = "Dokumen berhasil diunggah."


class PustakaUbah(PustakaSimpanMixin, PustakaCfg, UbahView):
    form_class = DokumenForm


class PustakaHapus(PustakaCfg, HapusView):
    def form_valid(self, form):
        berkas = self.object.berkas
        respons = super().form_valid(form)
        berkas.delete(save=False)
        return respons


class PustakaUnduh(LoginRequiredMixin, View):
    """Unduh berkas lewat view (bukan URL media langsung) agar wajib login."""

    def get(self, request, pk):
        dokumen = get_object_or_404(Dokumen, pk=pk)
        try:
            berkas = dokumen.berkas.open("rb")
        except FileNotFoundError:
            raise Http404("Berkas tidak ditemukan di penyimpanan.")
        return FileResponse(berkas, as_attachment=True, filename=os.path.basename(dokumen.berkas.name))


# ===========================================================================
# H. KOMPONEN 6 - REKAP INDIKATOR
# ===========================================================================
def _baca_tahun(request) -> int:
    nilai = request.GET.get("tahun", "") or request.POST.get("tahun", "")
    return int(nilai) if nilai.isdigit() else tahun_default()


class IndikatorView(KomponenMixin, TemplateView):
    """Tabel indikator x triwulan + kartu ringkas untuk satu triwulan."""

    komponen = "indikator"
    prefix = "indikator"
    judul = "Rekap Indikator"
    template_name = "workspace/indikator.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        tahun = _baca_tahun(self.request)
        tw = int(self.request.GET["triwulan"]) if self.request.GET.get("triwulan", "") in ("1", "2", "3", "4") else triwulan_sekarang()
        ctx.update({
            "tahun": tahun, "triwulan": tw,
            "tahun_opsi": range(tahun_default() - 2, tahun_default() + 3),
            "baris": rekap_tahunan(tahun),
            "kartu": hitung_triwulan(tahun, tw),
            "bisa_ubah": boleh(self.request.user, "indikator", "ubah"),
        })
        return ctx


class TargetIndikatorView(KomponenMixin, TemplateView):
    """Form target indikator (6 indikator x 4 triwulan) - Project Leader/Tim Teknis."""

    komponen = "indikator"
    prefix = "indikator"
    judul = "Atur Target Indikator"
    template_name = "workspace/indikator_target.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not boleh(request.user, "indikator", "ubah"):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        tahun = _baca_tahun(self.request)
        tersimpan = {(t.kode, t.triwulan): t.target for t in TargetIndikator.objects.filter(tahun=tahun)}
        ctx.update({
            "tahun": tahun,
            "tahun_opsi": range(tahun_default() - 2, tahun_default() + 3),
            "baris": [
                {
                    "indikator": ind,
                    "sel": [
                        {"triwulan": tw, "nama": f"t_{ind.kode}_{tw}", "nilai": tersimpan.get((ind.kode, tw), "")}
                        for tw in (1, 2, 3, 4)
                    ],
                }
                for ind in DAFTAR_INDIKATOR
            ],
        })
        return ctx

    def post(self, request, *args, **kwargs):
        tahun = _baca_tahun(request)
        salah = 0
        for ind in DAFTAR_INDIKATOR:
            for tw in (1, 2, 3, 4):
                mentah = request.POST.get(f"t_{ind.kode}_{tw}", "").strip().replace(",", ".")
                kunci = {"kode": ind.kode, "tahun": tahun, "triwulan": tw}
                if mentah == "":
                    TargetIndikator.objects.filter(**kunci).delete()
                    continue
                try:
                    TargetIndikator.objects.update_or_create(**kunci, defaults={"target": Decimal(mentah)})
                except (InvalidOperation, ValueError):
                    salah += 1
        if salah:
            messages.warning(request, f"{salah} isian bukan angka yang valid dan dilewati.")
        else:
            messages.success(request, f"Target indikator tahun {tahun} berhasil disimpan.")
        return redirect(f"{reverse('indikator')}?tahun={tahun}")


# ===========================================================================
# I. KOMPONEN 7-10 - INPUT, DAFTAR, EDIT, HAPUS, & UNDUH EXCEL PENCAPAIAN OPD
# ===========================================================================
@login_required
def get_jenis_data_by_opd(request):
    opd_id = request.GET.get("opd_id", "").strip()
    if _is_pic_terbatas(request.user):
        opd_id = request.user.opd_id or ""
    data = list(
        JenisData.objects.filter(opd_id=opd_id).values("inisial_jenis_data", "nama_jenis_data")
    )
    return JsonResponse(data, safe=False)


@login_required
def get_subsektor_by_jenis_data(request):
    jenis_data_id = request.GET.get("jenis_data_id", "").strip()
    qs = Subsektor.objects.filter(jenis_data_id=jenis_data_id)
    if _is_pic_terbatas(request.user):
        if request.user.opd_id:
            qs = qs.filter(jenis_data__opd_id=request.user.opd_id)
        else:
            qs = qs.none()
    data = list(qs.values("inisial_subsektor", "nama_subsektor"))
    return JsonResponse(data, safe=False)


@login_required
def get_komoditas_by_subsektor(request):
    subsektor_id = request.GET.get("subsektor_id", "").strip()
    qs = Komoditas.objects.filter(subsektor_id=subsektor_id)
    if _is_pic_terbatas(request.user):
        if request.user.opd_id:
            qs = qs.filter(subsektor__jenis_data__opd_id=request.user.opd_id)
        else:
            qs = qs.none()
    data = list(qs.values("inisial_komoditas", "nama_komoditas"))
    return JsonResponse(data, safe=False)


@login_required
def get_pic_by_opd(request):
    opd_pk = request.GET.get("opd_id", "").strip()
    qs = User.objects.filter(peran=PERAN_PIC).select_related("opd")
    if opd_pk:
        qs_filter = qs.filter(opd_id=opd_pk)
        if qs_filter.exists():
            qs = qs_filter
    data = [{"id": u.pk, "nama": f"{u.nama_tampil} ({u.opd})" if u.opd else u.nama_tampil} for u in qs]
    return JsonResponse(data, safe=False)


@login_required
def tambah_pencapaian_view(request):
    if request.method == "POST":
        form = PencapaianDataForm(request.POST, user=request.user)
        if form.is_valid():
            obj = form.save(commit=False)
            if _is_pic_terbatas(request.user):
                if not request.user.opd_id:
                    messages.error(request, "Akun PIC Anda belum terhubung ke OPD mana pun.")
                    return redirect("daftar_pencapaian")
                obj.opd_id = request.user.opd_id
                obj.diinput_oleh = request.user
                obj.save()
            messages.success(request, "Data OPD Berhasil ditambahkan")
            return redirect("daftar_pencapaian")
    else:
        form = PencapaianDataForm(user=request.user)

    context = {
        "form": form,
        "upload_form": PencapaianUploadExcelForm(user=request.user),
        "aktif": "tambah_pencapaian",
    }
    return render(request, "crud/form_pencapaian.html", context)


class HasilDataOpd(KomponenMixin, TemplateView):
    """Tabel indikator x triwulan + kartu ringkas untuk satu triwulan."""

    komponen = "data_hasil"
    prefix = "data_hasil"
    judul = "Data Hasil Input OPD"
    template_name = "crud/form_pencapaian.html"


@login_required
def daftar_pencapaian_view(request):
    pencapaian_list = (
        PencapaianData.objects
        .select_related("opd", "jenis_data", "subsektor", "komoditas", "diinput_oleh")
        .order_by("-id")
    )

    if _is_pic_terbatas(request.user):
        if request.user.opd_id:
            pencapaian_list = pencapaian_list.filter(opd_id=request.user.opd_id)
        else:
            pencapaian_list = pencapaian_list.none()

    get = request.GET
    q = get.get("q", "").strip()
    opd_dipilih = get.get("opd", "").strip()
    jenis_data_dipilih = get.get("jenis_data", "").strip()
    subsektor_dipilih = get.get("subsektor", "").strip()
    tahun_dipilih = get.get("tahun", "").strip()
    triwulan_dipilih = get.get("triwulan", "").strip()

    if q:
        pencapaian_list = pencapaian_list.filter(
            Q(opd__nama_opd__icontains=q)
            | Q(opd__inisial_opd__icontains=q)
            | Q(jenis_data__nama_jenis_data__icontains=q)
            | Q(subsektor__nama_subsektor__icontains=q)
            | Q(komoditas__nama_komoditas__icontains=q)
            | Q(diinput_oleh__username__icontains=q)
            | Q(diinput_oleh__first_name__icontains=q)
            | Q(diinput_oleh__last_name__icontains=q)
        )

    if opd_dipilih and not _is_pic_terbatas(request.user):
        pencapaian_list = pencapaian_list.filter(opd_id=opd_dipilih)

    if jenis_data_dipilih:
        pencapaian_list = pencapaian_list.filter(jenis_data_id=jenis_data_dipilih)

    if subsektor_dipilih:
        pencapaian_list = pencapaian_list.filter(subsektor_id=subsektor_dipilih)

    if tahun_dipilih.isdigit():
        pencapaian_list = pencapaian_list.filter(tahun=int(tahun_dipilih))

    if triwulan_dipilih:
        pencapaian_list = pencapaian_list.filter(triwulan=triwulan_dipilih)

    opd_opsi = OPD.objects.all()
    if _is_pic_terbatas(request.user):
        opd_opsi = opd_opsi.filter(pk=request.user.opd_id) if request.user.opd_id else OPD.objects.none()

    jenis_data_opsi = JenisData.objects.all()
    subsektor_opsi = Subsektor.objects.all()
    if _is_pic_terbatas(request.user):
        if request.user.opd_id:
            jenis_data_opsi = jenis_data_opsi.filter(opd_id=request.user.opd_id)
            subsektor_opsi = subsektor_opsi.filter(jenis_data__opd_id=request.user.opd_id)
        else:
            jenis_data_opsi = JenisData.objects.none()
            subsektor_opsi = Subsektor.objects.none()

    tahun_skrg = tahun_default()
    tahun_opsi = (
        PencapaianData.objects.exclude(tahun__isnull=True)
        .values_list("tahun", flat=True)
        .distinct()
        .order_by("-tahun")
    )
    daftar_tahun = sorted(set(list(tahun_opsi) + list(range(tahun_skrg - 2, tahun_skrg + 3))), reverse=True)

    context = {
        "pencapaian_list": pencapaian_list,
        "aktif": "daftar_pencapaian",
        "q": q,
        "opd_opsi": opd_opsi,
        "jenis_data_opsi": jenis_data_opsi,
        "subsektor_opsi": subsektor_opsi,
        "tahun_opsi": daftar_tahun,
        "triwulan_opsi": ["TW I", "TW II", "TW III", "TW IV"],
        "opd_dipilih": opd_dipilih,
        "jenis_data_dipilih": jenis_data_dipilih,
        "subsektor_dipilih": subsektor_dipilih,
        "tahun_dipilih": tahun_dipilih,
        "triwulan_dipilih": triwulan_dipilih,
        "dibatasi": _is_pic_terbatas(request.user),
    }
    return render(request, "crud/daftar_pencapaian.html", context)


class EditPencapaianView(LoginRequiredMixin, UpdateView):
    model = PencapaianData
    form_class = EditPencapaianForm
    template_name = "crud/edit_pencapaian.html"
    success_url = reverse_lazy("daftar_pencapaian")

    def get_queryset(self):
        qs = super().get_queryset()
        if _is_pic_terbatas(self.request.user):
            if self.request.user.opd_id:
                return qs.filter(opd_id=self.request.user.opd_id)
            return qs.none()
        return qs

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        obj = self.object
        if obj and obj.pk:
            # Pastikan queryset dropdown identitas data terisi sesuai baris yang diedit lalu dikunci
            relasi_map = {
                "opd": (OPD, obj.opd_id),
                "jenis_data": (JenisData, obj.jenis_data_id),
                "subsektor": (Subsektor, obj.subsektor_id),
                "komoditas": (Komoditas, obj.komoditas_id),
            }
            for nama_field, (mdl, pk_val) in relasi_map.items():
                if nama_field in form.fields:
                    if pk_val:
                        form.fields[nama_field].queryset = mdl.objects.filter(pk=pk_val)
                    form.fields[nama_field].disabled = True
                    form.fields[nama_field].required = False
        return form

    def form_valid(self, form):
        form.instance.diinput_oleh = self.request.user
        messages.success(self.request, "Data pencapaian OPD berhasil diperbarui.")
        return super().form_valid(form)


class HapusPencapaianView(LoginRequiredMixin, DeleteView):
    model = PencapaianData
    template_name = "crud/hapus.html"
    success_url = reverse_lazy("daftar_pencapaian")

    def get_queryset(self):
        qs = super().get_queryset()
        if _is_pic_terbatas(self.request.user):
            if self.request.user.opd_id:
                return qs.filter(opd_id=self.request.user.opd_id)
            return qs.none()
        return qs


@login_required
def export_pencapaian_excel(request):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pencapaian Data OPD"

    headers = [
        "NO", "NAMA OPD", "JENIS DATA", "SUBSEKTOR",
        "KOMODITAS", "SATUAN", "TAHUN", "TRIWULAN", "NILAI",
        "FENOMENA", "DIINPUT OLEH", "TIMESTAMP",
    ]
    ws.append(headers)

    header_fill = PatternFill(start_color="FDEEE3", end_color="FDEEE3", fill_type="solid")
    header_font = Font(bold=True, color="333333")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    queryset = (
        PencapaianData.objects
        .select_related("opd", "jenis_data", "subsektor", "komoditas", "diinput_oleh")
        .order_by("id")
    )
    if _is_pic_terbatas(request.user):
        if request.user.opd_id:
            queryset = queryset.filter(opd_id=request.user.opd_id)
        else:
            queryset = queryset.none()

    for idx, data in enumerate(queryset, start=1):
        ts_sumber = getattr(data, "diubah", None) or getattr(data, "dibuat", None)
        timestamp_str = (
            timezone.localtime(ts_sumber).strftime("%Y-%m-%d %H:%M:%S")
            if ts_sumber
            else "-"
        )
        u = data.diinput_oleh
        if u:
            penginput = (
                getattr(u, "nama_tampil", "")
                or getattr(u, "nama_lengkap", "")
                or u.get_full_name()
                or u.username
            )
        else:
            penginput = "-"

        ws.append([
            idx,
            data.opd.nama_opd if data.opd else "-",
            data.jenis_data.nama_jenis_data if data.jenis_data else "-",
            data.subsektor.nama_subsektor if data.subsektor else "-",
            data.komoditas.nama_komoditas if data.komoditas else "-",
            data.jenis_data.satuan if data.jenis_data and data.jenis_data.satuan else "-",
            data.tahun,
            data.triwulan,
            data.nilai,
            getattr(data, "fenomena", "") or "-",
            penginput,
            timestamp_str,
        ])
        ws.cell(row=idx + 1, column=9).number_format = "#,##0.##"

    for col in ws.columns:
        max_length = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = max_length + 4

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = 'attachment; filename="daftar_pencapaian_opd.xlsx"'
    wb.save(response)
    return response


class PencapaianTemplateExcelView(LoginRequiredMixin, View):
    """Menghasilkan template .xlsx berisi daftar komoditas + kolom Nilai dan Fenomena."""

    def get(self, request):
        subsektor_id = request.GET.get("subsektor", "").strip()
        tahun_raw = request.GET.get("tahun", "").strip()
        tw_raw = request.GET.get("triwulan", "").strip()

        if not subsektor_id:
            messages.warning(request, "Wajib memilih Subsektor terlebih dahulu sebelum mengunduh template Excel.")
            return redirect("tambah_pencapaian")

        tahun_val = int(tahun_raw) if tahun_raw.isdigit() else tahun_default()
        tw_val = tw_raw if tw_raw in {"TW I", "TW II", "TW III", "TW IV"} else "TW I"

        sub = get_object_or_404(
            Subsektor.objects.select_related("jenis_data", "jenis_data__opd"),
            pk=subsektor_id,
        )
        if _is_pic_terbatas(request.user) and sub.jenis_data.opd_id != request.user.opd_id:
            raise PermissionDenied("Anda hanya boleh mengunduh template untuk subsektor milik OPD Anda sendiri.")

        jd = sub.jenis_data
        opd = jd.opd

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Input Pencapaian"

        info_font = Font(bold=True, color="333333")
        info_fill = PatternFill(start_color="F5F5F5", end_color="F5F5F5", fill_type="solid")
        header_fill = PatternFill(start_color="FDEEE3", end_color="FDEEE3", fill_type="solid")
        header_font = Font(bold=True, color="333333")

        meta_rows = [
            ("INISIAL_SUBSEKTOR", sub.inisial_subsektor),
            ("NAMA_SUBSEKTOR", sub.nama_subsektor),
            ("JENIS_DATA", f"{jd.inisial_jenis_data} - {jd.nama_jenis_data}"),
            ("OPD", f"{opd.inisial_opd} - {opd.nama_opd}"),
            ("TAHUN", tahun_val),
            ("TRIWULAN", tw_val),
        ]
        for r_idx, (label, val) in enumerate(meta_rows, start=1):
            c1 = ws.cell(row=r_idx, column=1, value=label)
            c2 = ws.cell(row=r_idx, column=2, value=val)
            c1.font = info_font
            c2.fill = info_fill

        headers = ["inisial_komoditas", "nama_komoditas", "nilai", "fenomena"]
        for c_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=8, column=c_idx, value=h)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        daftar_komoditas = Komoditas.objects.filter(subsektor=sub).order_by("inisial_komoditas")
        for offset, kom in enumerate(daftar_komoditas, start=9):
            ws.cell(row=offset, column=1, value=kom.inisial_komoditas)
            ws.cell(row=offset, column=2, value=kom.nama_komoditas)
            ws.cell(row=offset, column=3, value="")
            ws.cell(row=offset, column=4, value="")

        ws.column_dimensions["A"].width = 24
        ws.column_dimensions["B"].width = 38
        ws.column_dimensions["C"].width = 18
        ws.column_dimensions["D"].width = 45

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        tw_slug = tw_val.replace(" ", "")
        response["Content-Disposition"] = (
            f'attachment; filename="template_pencapaian_{sub.inisial_subsektor}_{tahun_val}_{tw_slug}.xlsx"'
        )
        wb.save(response)
        return response


class PencapaianUploadExcelView(LoginRequiredMixin, FormView):
    """Memproses unggahan Excel pencapaian berdasarkan subsektor, tahun, dan triwulan terpilih."""

    form_class = PencapaianUploadExcelForm
    template_name = "crud/form_pencapaian.html"
    success_url = reverse_lazy("daftar_pencapaian")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault("form", PencapaianDataForm(user=self.request.user))
        ctx["upload_form"] = ctx.get("form")
        ctx["aktif"] = "tambah_pencapaian"
        return ctx

    def form_valid(self, form):
        subsektor_dipilih = form.cleaned_data["subsektor"]
        tahun_dipilih = int(form.cleaned_data["tahun"])
        tw_dipilih = str(form.cleaned_data["triwulan"]).strip().upper()

        if _is_pic_terbatas(self.request.user) and subsektor_dipilih.jenis_data.opd_id != self.request.user.opd_id:
            form.add_error("subsektor", "Anda hanya boleh mengunggah data untuk subsektor milik OPD Anda sendiri.")
            return self.form_invalid(form)

        berkas = form.cleaned_data["berkas_excel"]
        if not berkas.name.lower().endswith(".xlsx"):
            form.add_error("berkas_excel", "Format file harus .xlsx.")
            return self.form_invalid(form)

        try:
            wb = openpyxl.load_workbook(berkas, data_only=True)
            ws = wb.active
        except Exception:
            form.add_error("berkas_excel", "File Excel tidak dapat dibaca.")
            return self.form_invalid(form)

        label_a1 = str(ws.cell(row=1, column=1).value or "").strip().upper()
        kode_b1 = str(ws.cell(row=1, column=2).value or "").strip()
        if label_a1 == "INISIAL_SUBSEKTOR" and kode_b1 and kode_b1 != subsektor_dipilih.pk:
            form.add_error(
                "berkas_excel",
                f"Template milik subsektor '{kode_b1}', tidak sesuai dengan subsektor terpilih '{subsektor_dipilih.pk}'."
            )
            return self.form_invalid(form)

        jd = subsektor_dipilih.jenis_data
        opd = jd.opd

        header_row8 = str(ws.cell(row=8, column=1).value or "").strip().lower()
        mulai_baris = 9 if header_row8 == "inisial_komoditas" else 7

        # Ambil semua PK komoditas yang sudah ada di database untuk Tahun & Triwulan terpilih
        komoditas_tercatat = set(
            PencapaianData.objects.filter(
                tahun=tahun_dipilih,
                triwulan__iexact=tw_dipilih,
            ).values_list("komoditas_id", flat=True)
        )

        tersimpan, dilewati = 0, 0
        komoditas_duplikat = []

        for row in ws.iter_rows(min_row=mulai_baris, values_only=True):
            inisial_kom = str(row[0] or "").strip() if len(row) > 0 else ""
            nilai_raw = row[2] if len(row) > 2 else None
            fenomena_raw = str(row[3] or "").strip() if len(row) > 3 and row[3] is not None else ""

            if not inisial_kom and nilai_raw in (None, ""):
                continue

            kom_obj = Komoditas.objects.filter(pk__iexact=inisial_kom, subsektor=subsektor_dipilih).first()
            if not kom_obj or nilai_raw in (None, ""):
                dilewati += 1
                continue

            # Lewati jika komoditas sudah ada di database atau sudah diproses dari baris Excel sebelumnya
            if kom_obj.pk in komoditas_tercatat:
                if kom_obj.nama_komoditas not in komoditas_duplikat:
                    komoditas_duplikat.append(kom_obj.nama_komoditas)
                continue

            try:
                if isinstance(nilai_raw, str):
                    nilai_clean = nilai_raw.replace(".", "").replace(",", ".").strip()
                else:
                    nilai_clean = nilai_raw
                nilai_val = float(nilai_clean)
            except (TypeError, ValueError):
                dilewati += 1
                continue

            try:
                PencapaianData.objects.create(
                    opd=opd,
                    jenis_data=jd,
                    subsektor=subsektor_dipilih,
                    komoditas=kom_obj,
                    tahun=tahun_dipilih,
                    triwulan=tw_dipilih,
                    nilai=nilai_val,
                    fenomena=fenomena_raw,
                    diinput_oleh=self.request.user,
                )
                komoditas_tercatat.add(kom_obj.pk)
                tersimpan += 1
            except IntegrityError:
                komoditas_tercatat.add(kom_obj.pk)
                if kom_obj.nama_komoditas not in komoditas_duplikat:
                    komoditas_duplikat.append(kom_obj.nama_komoditas)

        if tersimpan:
            messages.success(
                self.request,
                f"Berhasil mengimpor {tersimpan} baris data ({subsektor_dipilih.nama_subsektor} · {tahun_dipilih} {tw_dipilih})"
                + (f" ({dilewati} baris kosong/tidak valid dilewati)." if dilewati else ".")
            )
        elif dilewati and not komoditas_duplikat:
            messages.warning(self.request, f"Tidak ada data yang disimpan ({dilewati} baris kosong atau tidak valid).")

        if komoditas_duplikat:
            daftar_dup = ", ".join(komoditas_duplikat[:5])
            sisa = f" dan {len(komoditas_duplikat) - 5} komoditas lainnya" if len(komoditas_duplikat) > 5 else ""
            messages.warning(
                self.request,
                f"{len(komoditas_duplikat)} komoditas dilewati karena data Tahun {tahun_dipilih} ({tw_dipilih}) sudah ada di database: {daftar_dup}{sisa}."
            )

        return super().form_valid(form)


# ===========================================================================
# K. MASTER DATA - OPD, JENIS DATA, SUBSEKTOR, KOMODITAS
# ===========================================================================
class MasterOPDCfg:
    komponen = "master_data"
    prefix = "master_opd"
    model = OPD
    judul = "Master OPD"
    jalur_opd = None


class MasterOPDDaftar(MasterOPDCfg, DaftarView):
    cari = ["inisial_opd", "nama_opd"]
    kolom = [("Inisial OPD", "inisial_opd"), ("Nama OPD", "nama_opd")]


class MasterOPDTambah(MasterOPDCfg, TambahView):
    form_class = OPDForm


class MasterOPDUbah(MasterOPDCfg, UbahView):
    form_class = OPDForm


class MasterOPDHapus(MasterOPDCfg, HapusView):
    pass


class MasterJenisDataCfg:
    komponen = "master_data"
    prefix = "master_jenis_data"
    model = JenisData
    judul = "Master Jenis Data"
    jalur_opd = None


class MasterJenisDataDaftar(MasterJenisDataCfg, DaftarView):
    cari = ["inisial_jenis_data", "nama_jenis_data", "satuan", "inisial_opd", "nama_opd"]
    relasi = ("opd",)
    kolom = [
        ("Inisial Jenis Data", "inisial_jenis_data"),
        ("Nama Jenis Data", "nama_jenis_data"),
        ("Satuan", "satuan"),
        ("Inisial OPD", "opd.inisial_opd"),
        ("Nama OPD", "nama_opd"),
    ]


class MasterJenisDataTambah(MasterJenisDataCfg, TambahView):
    form_class = JenisDataForm


class MasterJenisDataUbah(MasterJenisDataCfg, UbahView):
    form_class = JenisDataForm


class MasterJenisDataHapus(MasterJenisDataCfg, HapusView):
    pass


class MasterSubsektorCfg:
    komponen = "master_data"
    prefix = "master_subsektor"
    model = Subsektor
    judul = "Master Subsektor"
    jalur_opd = None


class MasterSubsektorDaftar(MasterSubsektorCfg, DaftarView):
    cari = ["inisial_subsektor", "nama_subsektor", "inisial_jenis_data", "nama_jenis_data", "satuan", "inisial_opd"]
    relasi = ("jenis_data", "jenis_data__opd")
    kolom = [
        ("Inisial Subsektor", "inisial_subsektor"),
        ("Nama Subsektor", "nama_subsektor"),
        ("Inisial Jenis Data", "jenis_data.inisial_jenis_data"),
        ("Nama Jenis Data", "nama_jenis_data"),
        ("Satuan", "jenis_data.satuan"),
        ("Inisial OPD", "inisial_opd"),
    ]


class MasterSubsektorTambah(MasterSubsektorCfg, TambahView):
    form_class = SubsektorForm


class MasterSubsektorUbah(MasterSubsektorCfg, UbahView):
    form_class = SubsektorForm


class MasterSubsektorHapus(MasterSubsektorCfg, HapusView):
    pass


class MasterKomoditasCfg:
    komponen = "master_data"
    prefix = "master_komoditas"
    model = Komoditas
    judul = "Master Komoditas"
    jalur_opd = None


class MasterKomoditasDaftar(MasterKomoditasCfg, DaftarView):
    cari = ["inisial_komoditas", "nama_komoditas", "inisial_subsektor", "nama_subsektor", "inisial_jenis_data", "inisial_opd"]
    relasi = ("subsektor", "subsektor__jenis_data", "subsektor__jenis_data__opd")
    kolom = [
        ("Inisial Komoditas", "inisial_komoditas"),
        ("Nama Komoditas", "nama_komoditas"),
        ("Inisial Subsektor", "subsektor.inisial_subsektor"),
        ("Nama Subsektor", "nama_subsektor"),
        ("Inisial Jenis Data", "inisial_jenis_data"),
        ("Inisial OPD", "inisial_opd"),
    ]


class MasterKomoditasTambah(MasterKomoditasCfg, TambahView):
    form_class = KomoditasForm


class MasterKomoditasUbah(MasterKomoditasCfg, UbahView):
    form_class = KomoditasForm


class MasterKomoditasHapus(MasterKomoditasCfg, HapusView):
    pass


class MasterKomoditasTemplateExcelView(LoginRequiredMixin, View):
    """Menghasilkan file template .xlsx khusus untuk subsektor yang dipilih."""

    def get(self, request):
        if not boleh(request.user, "master_data", "tambah"):
            raise PermissionDenied

        subsektor_id = request.GET.get("subsektor", "").strip()
        if not subsektor_id:
            messages.warning(request, "Pilih Subsektor terlebih dahulu sebelum mengunduh template Excel.")
            return redirect("master_komoditas_upload")

        sub = get_object_or_404(
            Subsektor.objects.select_related("jenis_data", "jenis_data__opd"),
            pk=subsektor_id,
        )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Template Komoditas"

        info_label_font = Font(bold=True, color="333333")
        info_val_fill = PatternFill(start_color="F5F5F5", end_color="F5F5F5", fill_type="solid")
        header_fill = PatternFill(start_color="FDEEE3", end_color="FDEEE3", fill_type="solid")
        header_font = Font(bold=True, color="333333")

        identitas = [
            ("INISIAL_SUBSEKTOR", sub.inisial_subsektor),
            ("NAMA_SUBSEKTOR", sub.nama_subsektor),
            ("JENIS_DATA", f"{sub.jenis_data.inisial_jenis_data} - {sub.jenis_data.nama_jenis_data}"),
            ("OPD", f"{sub.jenis_data.opd.inisial_opd} - {sub.jenis_data.opd.nama_opd}"),
        ]
        for row_idx, (kunci, nilai) in enumerate(identitas, start=1):
            c_key = ws.cell(row=row_idx, column=1, value=kunci)
            c_val = ws.cell(row=row_idx, column=2, value=nilai)
            c_key.font = info_label_font
            c_val.fill = info_val_fill

        ws.cell(row=6, column=1, value="inisial_komoditas")
        ws.cell(row=6, column=2, value="nama_komoditas")
        for col_idx in (1, 2):
            cell = ws.cell(row=6, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        ws.cell(row=7, column=1, value=f"{sub.inisial_subsektor}-001")
        ws.cell(row=7, column=2, value="Contoh Nama Komoditas")

        ws.column_dimensions["A"].width = 28
        ws.column_dimensions["B"].width = 45

        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        filename = f"template_komoditas_{sub.inisial_subsektor}.xlsx"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        wb.save(response)
        return response


class MasterKomoditasUploadView(KomponenMixin, FormView):
    """Halaman khusus unduh template berdasarkan subsektor & upload Excel komoditas."""

    komponen = "master_data"
    prefix = "master_komoditas"
    judul = "Upload Excel Master Komoditas"
    form_class = KomoditasUploadExcelForm
    template_name = "crud/upload_komoditas.html"
    success_url = reverse_lazy("master_komoditas_daftar")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not boleh(request.user, self.komponen, "tambah"):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        initial = super().get_initial()
        sub_id = self.request.GET.get("subsektor", "").strip()
        if sub_id:
            initial["subsektor"] = sub_id
        return initial

    def form_valid(self, form):
        berkas = form.cleaned_data.get("berkas_excel")
        subsektor_dipilih = form.cleaned_data["subsektor"]

        if not berkas:
            form.add_error("berkas_excel", "Pilih file Excel (.xlsx) yang akan diunggah.")
            return self.form_invalid(form)

        if not berkas.name.lower().endswith(".xlsx"):
            form.add_error("berkas_excel", "Format file harus .xlsx.")
            return self.form_invalid(form)

        try:
            wb = openpyxl.load_workbook(berkas, data_only=True)
            ws = wb.active
        except Exception:
            form.add_error("berkas_excel", "File Excel tidak dapat dibaca. Pastikan menggunakan template yang disediakan.")
            return self.form_invalid(form)

        label_a1 = str(ws.cell(row=1, column=1).value or "").strip().upper()
        kode_b1 = str(ws.cell(row=1, column=2).value or "").strip()

        target_subsektor = subsektor_dipilih
        if label_a1 == "INISIAL_SUBSEKTOR" and kode_b1:
            sub_dari_file = Subsektor.objects.filter(pk=kode_b1).first()
            if not sub_dari_file:
                form.add_error("berkas_excel", f"Inisial subsektor '{kode_b1}' di dalam file tidak ditemukan di database.")
                return self.form_invalid(form)
            if sub_dari_file.pk != subsektor_dipilih.pk:
                form.add_error(
                    "berkas_excel",
                    f"Template ini milik subsektor {sub_dari_file}, tidak cocok dengan pilihan form ({subsektor_dipilih})."
                )
                return self.form_invalid(form)
            target_subsektor = sub_dari_file
            mulai_baris = 7
        else:
            mulai_baris = 2

        dibuat, diperbarui, dilewati = 0, 0, 0
        for row in ws.iter_rows(min_row=mulai_baris, values_only=True):
            inisial = str(row[0] or "").strip() if len(row) > 0 else ""
            nama = str(row[1] or "").strip() if len(row) > 1 else ""

            if not inisial and not nama:
                continue
            if not inisial or not nama:
                dilewati += 1
                continue

            _, created = Komoditas.objects.update_or_create(
                inisial_komoditas=inisial,
                defaults={
                    "subsektor": target_subsektor,
                    "nama_komoditas": nama,
                },
            )
            if created:
                dibuat += 1
            else:
                diperbarui += 1

        messages.success(
            self.request,
            f"Upload selesai untuk subsektor {target_subsektor.nama_subsektor}: "
            f"{dibuat} komoditas ditambahkan, {diperbarui} diperbarui"
            + (f", {dilewati} baris tidak lengkap dilewati." if dilewati else ".")
        )
        return super().form_valid(form)

@login_required
def hapus_pencapaian_massal(request):
    if request.method != "POST":
        return redirect("daftar_pencapaian")

    ids_raw = request.POST.getlist("selected_ids")
    ids = []
    for raw in ids_raw:
        if str(raw).isdigit():
            ids.append(int(raw))

    if not ids:
        messages.warning(request, "Pilih minimal satu baris data terlebih dahulu sebelum menghapus.")
        return redirect("daftar_pencapaian")

    qs = PencapaianData.objects.filter(pk__in=ids)
    if _is_pic_terbatas(request.user):
        if request.user.opd_id:
            qs = qs.filter(opd_id=request.user.opd_id)
        else:
            qs = qs.none()

    jumlah = qs.count()
    if jumlah == 0:
        messages.warning(request, "Tidak ada data yang dapat dihapus atau data tidak sesuai hak akses OPD Anda.")
        return redirect("daftar_pencapaian")

    qs.delete()
    messages.success(request, f"{jumlah} data pencapaian berhasil dihapus.")
    return redirect("daftar_pencapaian")

