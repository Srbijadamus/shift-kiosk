#!/usr/bin/env python3
"""Seed 68 agents and 43 WIC centers into the ShiftKiosk database."""
import configparser, pyodbc, sys

cfg = configparser.ConfigParser()
cfg.read("C:/ShiftKiosk/server/server_config.ini", encoding="utf-8")
DB_SERVER = cfg["Database"]["server"]
DB_NAME   = cfg["Database"]["database"]
DB_DRIVER = cfg["Database"]["driver"]

def get_conn():
    last = None
    for drv in ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server", DB_DRIVER]:
        try:
            return pyodbc.connect(
                f"DRIVER={{{drv}}};SERVER={DB_SERVER};DATABASE={DB_NAME};"
                f"Trusted_Connection=yes;TrustServerCertificate=yes;", timeout=5)
        except Exception as e:
            last = e
    raise RuntimeError(f"DB connection failed: {last}")

def _s(v):
    return "" if v in (None, "-", "") else v

AGENTS = [
    {"name":"Aakash Som","primary_kid":"A81657","secondary_kid":"A81768","infosys_email":"aakash.som@infosys.com","eon_email":"Aakash.Som.external@eon.com","wic_location":"Salzgitter"},
    {"name":"Abdulrahman Aldera","primary_kid":"A73442","secondary_kid":"A73462","infosys_email":"abdulrahman.aldera@infosys.com","eon_email":"Abdulrahman.Aldera.External@eon.com","wic_location":"Stade | Standland"},
    {"name":"Adam Szilvagyi","primary_kid":"A80925","secondary_kid":"A80957","infosys_email":"adam.szilvagyi@infosys.com","eon_email":"Adam.Szilvagyi.external@eon.com","wic_location":"Landshut | Essenbach"},
    {"name":"Ahmad Dabbas","primary_kid":"A81394","secondary_kid":"A81449","infosys_email":"ahmad.dabbas@infosys.com","eon_email":"Ahmad.Dabbas.external@eon.com","wic_location":"Salzgitter"},
    {"name":"Aman Kedo","primary_kid":"A79697","secondary_kid":"A79906","infosys_email":"aman.kedo@infosys.com","eon_email":"amani.kedo.external@eon.com","wic_location":"Recklinghausen | Arnsberg | Essen"},
    {"name":"Amir Nassri","primary_kid":"A79647","secondary_kid":"A79744","infosys_email":"amir.nassri@infosys.com","eon_email":"amir.nassri.external1@eon.com","wic_location":"Quickborn"},
    {"name":"Angelika Weber","primary_kid":"A65019","secondary_kid":"A65416","infosys_email":"angelika.weber@infosys.com","eon_email":"Angelika.Weber.external@eon.com","wic_location":"Wesel | Arnsberg"},
    {"name":"Anisha Nellikka Panikkan","primary_kid":"A80245","secondary_kid":"A80351","infosys_email":"anisha.panikkan@infosys.com","eon_email":"Anisha.Nellikka.Panikkan.external@eon.com","wic_location":"Muenchen | Landshut"},
    {"name":"Binod Dutta","primary_kid":"B29884","secondary_kid":"B29903","infosys_email":"binod.dutta@infosys.com","eon_email":"Binod.Dutta.external@eon.com","wic_location":"Pfaffenhofen"},
    {"name":"Bishal Maharjan","primary_kid":"B29243","secondary_kid":"B29265","infosys_email":"bishal.maharjan@infosys.com","eon_email":"bishal.maharjan.external@eon.com","wic_location":"Hamburg"},
    {"name":"Burak Kurtulmaz","primary_kid":"B25462","secondary_kid":"B25481","infosys_email":"burak.kurtulmaz@infosys.com","eon_email":"burak.kurtulmaz.external@eon.com","wic_location":"Saffig"},
    {"name":"Christian Martino","primary_kid":"C43776","secondary_kid":"C43836","infosys_email":"christian.martino@infosys.com","eon_email":"Christian.Martino.external@eon.com","wic_location":"Essen | Dortmund"},
    {"name":"Christoph Ulatowski","primary_kid":"C40658","secondary_kid":"C40728","infosys_email":"christoph.ulatowski@infosys.com","eon_email":"christoph.ulatowski.external@eon.com","wic_location":"Neuss"},
    {"name":"Christos Kyrillidis","primary_kid":"C44238","secondary_kid":"C44289","infosys_email":"christos.kyrillidis@infosys.com","eon_email":"Christos.Kyrillidis.external@eon.com","wic_location":"Pfaffenhofen"},
    {"name":"Dennis Markus","primary_kid":"D43156","secondary_kid":"D43759","infosys_email":"dennis.markus@infosys.com","eon_email":"dennis.markus.external@eon.com","wic_location":"Potsdam"},
    {"name":"Dennis Obazee","primary_kid":"D44372","secondary_kid":"D44405","infosys_email":"dennis.obazee@infosys.com","eon_email":"Dennis.Obazee.external@eon.com","wic_location":"Muenster | Osnabrueck"},
    {"name":"Dmytro Shelikhov","primary_kid":"D45199","secondary_kid":"D45250","infosys_email":"dmytro.shelikhov@infosys.com","eon_email":"Dmytro.Shelikhov.external@eon.com","wic_location":"Regensburg"},
    {"name":"Elaheh Ramzi","primary_kid":"E26548","secondary_kid":"E26561","infosys_email":"elaheh.ramzi@infosys.com","eon_email":"Elaheh.Ramzi.external@eon.com","wic_location":"Neu-Isenburg"},
    {"name":"Elias Erdem","primary_kid":"E26615","secondary_kid":"E26618","infosys_email":"elias.erdem@infosys.com","eon_email":"Elias.Erdem.external@eon.com","wic_location":"Hamburg"},
    {"name":"Erdal Coskun","primary_kid":"E21423","secondary_kid":"E23989","infosys_email":"erdal.coskun@infosys.com","eon_email":"Erdal.Coskun.External@eon.com","wic_location":"Essen"},
    {"name":"Erik Goecks","primary_kid":"E26074","secondary_kid":"E26100","infosys_email":"erik.siebecke@infosys.com","eon_email":"erik.goecks.external@eon.com","wic_location":"Berlin"},
    {"name":"Eyup Akyurek","primary_kid":"E22918","secondary_kid":"E22920","infosys_email":"eyup.akyurek@infosys.com","eon_email":"Eyuep.Akyuerek.external@eon.com","wic_location":"Munich"},
    {"name":"Felix Spindler","primary_kid":"F23636","secondary_kid":"F23650","infosys_email":"felix.spindler@infosys.com","eon_email":"Felix.Spindler.external@eon.com","wic_location":"Halle"},
    {"name":"Francois Sicot","primary_kid":"F23403","secondary_kid":"F23405","infosys_email":"francois.sicot@infosys.com","eon_email":"Francois.Sicot.external@eon.com","wic_location":"Bamberg"},
    {"name":"Hamyaz Pathan","primary_kid":"H34111","secondary_kid":"H34131","infosys_email":"hamyaz.pathan@infosys.com","eon_email":"Hamyaz.Pathan.external@eon.com","wic_location":"Potsdam | Fuerstenwalde | Berlin | Demmin"},
    {"name":"Hamza Forrousso","primary_kid":"H34487","secondary_kid":"H34512","infosys_email":"hamza.forrousso@infosys.com","eon_email":"Hamza.Forrousso.external@eon.com","wic_location":"Rendsburg"},
    {"name":"Hesham Montasser","primary_kid":"H33776","secondary_kid":"H33826","infosys_email":"hesham.montasser@infosys.com","eon_email":"hesham.montasser.external@eon.com","wic_location":"Saarbruecken"},
    {"name":"Holger Kuhlmann","primary_kid":"H29193","secondary_kid":"H29204","infosys_email":"holger.kuhlmann@infosys.com","eon_email":"holger.kuhlmann1.external@eon.com","wic_location":"Essen | Dortmund"},
    {"name":"Holger Petzholdt","primary_kid":"H29101","secondary_kid":"H29105","infosys_email":"holger.petzholdt01@infosys.com","eon_email":"Holger.Petzholdt.external@eon.com","wic_location":"Emmerthal"},
    {"name":"Ion Bodnariuc","primary_kid":"I18521","secondary_kid":"I18532","infosys_email":"ion.bodnariuc@infosys.com","eon_email":"Ion.Bodnariuc.external@eon.com","wic_location":"Halle"},
    {"name":"Jannik Borner","primary_kid":"J51104","secondary_kid":"J51116","infosys_email":"jannik.borner@infosys.com","eon_email":"jannik.borner.external@eon.com","wic_location":"Brokdorf"},
    {"name":"Jens Dotsch","primary_kid":"J68039","secondary_kid":"","infosys_email":"jens.dotsch@infosys.com","eon_email":"","wic_location":"Salzgitter | Helmstedt"},
    {"name":"Joel Broring","primary_kid":"J59326","secondary_kid":"J59337","infosys_email":"joel.broring@infosys.com","eon_email":"Joel.Broering.external@eon.com","wic_location":"Stade | Standland"},
    {"name":"John Daniel Wendland","primary_kid":"J57815","secondary_kid":"J57971","infosys_email":"johndaniel.wendland@infosys.com","eon_email":"John-Daniel.Wendland.External@eon.com","wic_location":"Essenbach"},
    {"name":"Kaan Arslan","primary_kid":"K41008","secondary_kid":"K41098","infosys_email":"kaan.arslan@infosys.com","eon_email":"kaan.arslan.external@eon.com","wic_location":"Essen"},
    {"name":"Kamil Filipowicz","primary_kid":"K40479","secondary_kid":"K40557","infosys_email":"kamil.filipowicz@infosys.com","eon_email":"kamil.filipowicz.external@eon.com","wic_location":"Augsburg"},
    {"name":"Kavinraj Pathmanathan","primary_kid":"K37144","secondary_kid":"K38953","infosys_email":"kavinraj.p@infosys.com","eon_email":"Kavin.Pathmanathan.external@eon.com","wic_location":"Essen"},
    {"name":"Kevin Heynen","primary_kid":"K35422","secondary_kid":"K35458","infosys_email":"kevin.heynen@infosys.com","eon_email":"kevin.heynen.external@eon.com","wic_location":"Essen"},
    {"name":"Khaled Alali","primary_kid":"K41452","secondary_kid":"K41469","infosys_email":"khaled.alali@infosys.com","eon_email":"Khaled.Alali.external@eon.com","wic_location":"Munich | Landshut"},
    {"name":"Klaus Friedrich","primary_kid":"K40212","secondary_kid":"K40639","infosys_email":"klaus.friedrich01@infosys.com","eon_email":"klaus.friedrich.external@eon.com","wic_location":"Fuerstenwalde"},
    {"name":"Krishnendu Das","primary_kid":"K41065","secondary_kid":"K41083","infosys_email":"krishnendu.das01@infosys.com","eon_email":"krishnendu.das.external@eon.com","wic_location":"Berlin | Brandenburg"},
    {"name":"Lukas Schiefele","primary_kid":"L26183","secondary_kid":"L26198","infosys_email":"lukas.scheifele@infosys.com","eon_email":"Lukas.Scheifele.external@eon.com","wic_location":"Hannover | Emmerthal | Grafenrheinfeld | Stade | Stadland"},
    {"name":"Mahboubeh Abdighara","primary_kid":"M98548","secondary_kid":"M98587","infosys_email":"mahboubeh.abdighara@infosys.com","eon_email":"boubeh.Abdighara.external@eon.com","wic_location":"Muenster | Osnabrueck"},
    {"name":"Marcus Rusch","primary_kid":"M100548","secondary_kid":"M100649","infosys_email":"marcus.rusch@infosys.com","eon_email":"Marcus.Rusch.external@eon.com","wic_location":"Regensburg"},
    {"name":"Mariusz Kozinski","primary_kid":"M99927","secondary_kid":"M99934","infosys_email":"mariusz.kozinski@infosys.com","eon_email":"Mariusz.Kozinski.external@eon.com","wic_location":"Bamberg"},
    {"name":"Mark Bachmann","primary_kid":"M73873","secondary_kid":"M73911","infosys_email":"mark.bachmann@infosys.com","eon_email":"Mark.Bachmann1.external@eon.com","wic_location":"Essen"},
    {"name":"Merlin Voss","primary_kid":"M99198","secondary_kid":"M99378","infosys_email":"merlin.voss@infosys.com","eon_email":"Merlin.Voss.external@eon.com","wic_location":"Helmstedt"},
    {"name":"Mohamad Nasir Amany","primary_kid":"M100791","secondary_kid":"M100845","infosys_email":"mohamadnasir.amany@infosys.com","eon_email":"Mohamad.Nasir.Amany.external@eon.com","wic_location":"Augsburg"},
    {"name":"Mohamed Khaled Mahmoud","primary_kid":"M99031","secondary_kid":"M99241","infosys_email":"mohamedkhaled.m@infosys.com","eon_email":"Mohamed.Khaled.Mahmoud.external@eon.com","wic_location":"Neu-Isenburg"},
    {"name":"Negin Bazmi","primary_kid":"N23935","secondary_kid":"N23947","infosys_email":"negin.bazmi@infosys.com","eon_email":"Negin.Bazmi.external@eon.com","wic_location":"Siegen"},
    {"name":"Olaf Wittenberg","primary_kid":"O6319","secondary_kid":"O6321","infosys_email":"olaf.wittenberg@infosys.com","eon_email":"Olaf.Wittenberg.external@eon.com","wic_location":"Hannover | Emmerthal"},
    {"name":"Onder Arslan","primary_kid":"O9045","secondary_kid":"","infosys_email":"onder.arslan@infosys.com","eon_email":"","wic_location":"Hamburg"},
    {"name":"Patrick Henschel","primary_kid":"P37233","secondary_kid":"P37250","infosys_email":"patrick.henschel@infosys.com","eon_email":"Patrick.Henschel.external@eon.com","wic_location":"Essen (RWE)"},
    {"name":"Rene Altmeyer","primary_kid":"R44968","secondary_kid":"R45047","infosys_email":"rene.altmeyer@infosys.com","eon_email":"rene.altmeyer.external@eon.com","wic_location":"Demmin"},
    {"name":"Sebastian Hoeck","primary_kid":"S60574","secondary_kid":"S60838","infosys_email":"sebastian.hock@infosys.com","eon_email":"sebastian.kersten.external@eon.com","wic_location":"Dortmund"},
    {"name":"Sebastian Lewandowski","primary_kid":"S75427","secondary_kid":"S75452","infosys_email":"sebastian.l@infosys.com","eon_email":"Sebastian.Lewandowski.external@eon.com","wic_location":"Demmin"},
    {"name":"Senthuran Shanmugalingam","primary_kid":"S74973","secondary_kid":"S75024","infosys_email":"senthuran.s@infosys.com","eon_email":"Senthuran.Shanmugalingam.external@eon.com","wic_location":"Helmstedt"},
    {"name":"Sina Sidharthan","primary_kid":"S74279","secondary_kid":"S74419","infosys_email":"sina.sidharthan@infosys.com","eon_email":"Sina.Sidharthan.external@eon.com","wic_location":"Augsburg | Landshut"},
    {"name":"Suhrab Sadieqy","primary_kid":"S73217","secondary_kid":"S73256","infosys_email":"suhrab.sadieqy@infosys.com","eon_email":"suhrab.sadieqy.external@eon.com","wic_location":"Saarbruecken | Trier"},
    {"name":"Tim Boger","primary_kid":"T33358","secondary_kid":"T33369","infosys_email":"tim.boger@infosys.com","eon_email":"Tim.Boeger.External@eon.com","wic_location":"Grafenrheinfeld"},
    {"name":"Viktor Winter","primary_kid":"V18959","secondary_kid":"","infosys_email":"viktor.winter@infosys.com","eon_email":"","wic_location":"Rendsburg | Brokdorf | Demmin"},
    {"name":"Yun Hee Oh","primary_kid":"Y6505","secondary_kid":"Y6508","infosys_email":"yunhee.oh@infosys.com","eon_email":"Yun-Hee.Oh.external@eon.com","wic_location":"Neuss"},
    {"name":"Ayten Karatas","primary_kid":"","secondary_kid":"","infosys_email":"","eon_email":"","wic_location":"Denbosch"},
    {"name":"Ivan Leurs","primary_kid":"","secondary_kid":"","infosys_email":"","eon_email":"","wic_location":"Denbosch | Zwolle"},
    {"name":"Yolanda Coppers","primary_kid":"","secondary_kid":"","infosys_email":"","eon_email":"","wic_location":"Denbosch"},
    {"name":"Mehmet Tigli","primary_kid":"","secondary_kid":"","infosys_email":"","eon_email":"","wic_location":"Pfaffenhofen"},
    {"name":"Mohammad Al Masalama","primary_kid":"","secondary_kid":"","infosys_email":"","eon_email":"","wic_location":""},
    {"name":"Kai Eric Kumlehn","primary_kid":"","secondary_kid":"","infosys_email":"","eon_email":"","wic_location":"Muenster | Osnabrueck | Recklinghausen"},
    {"name":"Stojnic Nebojsa","primary_kid":"","secondary_kid":"","infosys_email":"stojnic.nebojsa@infosys.com","eon_email":"","wic_location":""},
]

WIC_CENTERS = [
    {"city":"Arnsberg","location":"DE~59821~Arnsberg~Hellefelder Str. 8","address":"Hellefelder Str. 8","monday":"Closed","tuesday":"10:00 - 14:00","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Augsburg","location":"DE~86150~Augsburg~Schaezlerstr. 3","address":"Schaezlerstr. 3","monday":"7:30-12:00 12:30-16:00","tuesday":"7:30-12:00 12:30-16:00","wednesday":"7:30-12:00 12:30-16:00","thursday":"7:30-12:00 12:30-16:00","friday":"07:30 - 14:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Bamberg","location":"DE~96052~Bamberg~Doktor-Robert-Pfleger-Str. 20","address":"Doktor-Robert-Pfleger-Str. 20","monday":"08:00 - 16:00","tuesday":"08:00 - 16:00","wednesday":"08:00 - 16:00","thursday":"08:00 - 16:00","friday":"08:00 - 12:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Berlin - Brueckenstrasse","location":"DE~10179~Berlin~Brueckenstrasse 6","address":"Brueckenstrasse 6","monday":"Closed","tuesday":"09:00 - 17:00","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Berlin - Gaussstr.","location":"DE~10589~Berlin~Gaussstr. 11","address":"Gaussstr. 11","monday":"08:00 - 16:30","tuesday":"Closed","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Berlin - Koepenicker Str.","location":"DE~12355~Berlin~Koepenicker Str. 32","address":"Koepenicker Str. 32","monday":"Closed","tuesday":"08:00 - 16:30","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Brokdorf","location":"DE~25576~Brokdorf~Osterende","address":"Osterende","monday":"07:30 - 15:00","tuesday":"07:30 - 15:00","wednesday":"07:30 - 15:00","thursday":"07:30 - 15:00","friday":"07:30 - 15:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Demmin - Am Hanseufer","location":"DE~17109~Demmin~Am Hanseufer 2","address":"Am Hanseufer 2","monday":"08:00 - 15:00","tuesday":"10:00 - 12:00","wednesday":"08:00 - 15:00","thursday":"10:00 - 12:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Demmin - Woldeforster Str","location":"DE~17109~Demmin~Woldeforster Str. 6","address":"Woldeforster Str. 6","monday":"Closed","tuesday":"13:00 - 15:00","wednesday":"Closed","thursday":"13:00 - 15:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Dortmund","location":"DE~44139~Dortmund~Florianstrasse 15-21","address":"Florianstrasse 15-21","monday":"08:00 - 16:30","tuesday":"08:00 - 16:30","wednesday":"08:00 - 16:30","thursday":"08:00 - 16:30","friday":"08:00 - 16:30","saturday":"Closed","sunday":"Closed"},
    {"city":"Emmerthal","location":"DE~31860~Emmerthal~Kraftwerksgelaende","address":"Kraftwerksgelaende","monday":"08:30 - 15:30","tuesday":"08:30 - 15:30","wednesday":"08:30 - 15:30","thursday":"08:30 - 15:30","friday":"08:30 - 15:30","saturday":"Closed","sunday":"Closed"},
    {"city":"Essen - BP1","location":"DE~45131~Essen~Bruesseler Platz 1","address":"Bruesseler Platz 1","monday":"09:00 - 16:30","tuesday":"09:00 - 16:30","wednesday":"09:00 - 16:30","thursday":"09:00 - 16:30","friday":"09:00 - 12:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Essen - TK","location":"DE~45143~Essen~ThyssenKrupp Allee 1","address":"ThyssenKrupp Allee 1","monday":"08:00 - 16:00","tuesday":"08:00 - 16:00","wednesday":"08:00 - 16:00","thursday":"08:00 - 16:00","friday":"08:00 - 16:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Essenbach","location":"DE~84051~Essenbach~Dammstrasse","address":"Dammstrasse","monday":"08:00 - 15:30","tuesday":"08:00 - 15:30","wednesday":"08:00 - 15:30","thursday":"08:00 - 15:30","friday":"08:00 - 12:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Fuerstenwalde","location":"DE~15517~Fuerstenwalde~Langewahler Str. 60","address":"Langewahler Str. 60","monday":"08:00 - 15:00","tuesday":"08:00 - 12:00","wednesday":"08:00 - 15:00","thursday":"08:30 - 12:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Grafenrheinfeld","location":"DE~97506~Grafenrheinfeld~Kraftwerkstrasse","address":"Kraftwerkstrasse","monday":"07:30 - 15:00","tuesday":"07:30 - 15:00","wednesday":"07:30 - 15:00","thursday":"07:30 - 15:00","friday":"07:30 - 15:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Halle","location":"DE~06112~Halle (Saale)~Magdeburger Str. 51","address":"Magdeburger Str. 51","monday":"08:00 - 16:00","tuesday":"08:00 - 16:00","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Hamburg","location":"DE~20537~Hamburg~Normannenweg 9","address":"Normannenweg 9","monday":"09:00 - 17:00","tuesday":"09:00 - 17:00","wednesday":"09:00 - 17:00","thursday":"09:00 - 17:00","friday":"09:00 - 17:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Hannover","location":"DE~30459~Hannover~Ricklinger Stadtweg 123-127","address":"Ricklinger Stadtweg 123-127","monday":"09:00 - 12:00","tuesday":"09:00 - 15:00","wednesday":"09:00 - 15:00","thursday":"09:00 - 15:00","friday":"10:00 - 12:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Helmstedt","location":"DE~38350~Helmstedt~Schillerstr. 3","address":"Schillerstr. 3","monday":"09:00 - 17:00","tuesday":"09:00 - 17:00","wednesday":"09:00 - 17:00","thursday":"09:00 - 17:00","friday":"08:00 - 13:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Landshut","location":"DE~84036~Landshut~Kiem-Pauli Str. 2","address":"Kiem-Pauli Str. 2","monday":"Closed","tuesday":"Closed","wednesday":"Closed","thursday":"10:00 - 14:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Markkleeberg","location":"DE~04416~Markkleeberg~Friedrich-Ebert-Str. 26","address":"Friedrich-Ebert-Str. 26","monday":"Closed","tuesday":"Closed","wednesday":"08:00 - 16:00","thursday":"08:00 - 16:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Muelheim","location":"DE~45476~Muelheim~Moritzstr. 16-22","address":"Moritzstr. 16-22","monday":"Closed","tuesday":"Closed","wednesday":"Closed","thursday":"08:00 - 12:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Muenchen","location":"DE~80634~Muenchen~Arnulfstr. 203","address":"Arnulfstr. 203","monday":"09:30 - 12:00 / 14:00 - 16:00","tuesday":"09:30 - 12:00 / 14:00 - 16:00","wednesday":"09:30 - 12:00 / 14:00 - 16:00","thursday":"09:30 - 12:00 / 14:00 - 16:00","friday":"10:00 - 12:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Muenster","location":"DE~48163~Muenster~Weseler Str. 480","address":"Weseler Str. 480","monday":"Closed","tuesday":"08:00 - 12:00","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Neu-Isenburg","location":"DE~63263~Neu-Isenburg~Flughafenstr. 20","address":"Flughafenstr. 20","monday":"08:00 - 16:30","tuesday":"08:00 - 16:30","wednesday":"08:00 - 16:30","thursday":"08:00 - 16:30","friday":"08:00 - 16:30","saturday":"Closed","sunday":"Closed"},
    {"city":"Neuss","location":"DE~41460~Neuss~Collingstr. 2","address":"Collingstr. 2","monday":"Closed","tuesday":"Closed","wednesday":"08:00 - 16:00","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Osnabrueck","location":"DE~49074~Osnabrueck~Goethering 23-29","address":"Goethering 23-29","monday":"08:00 - 12:00","tuesday":"Closed","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Pfaffenhofen","location":"DE~85276~Pfaffenhofen~Draht 7","address":"Draht 7","monday":"08:00 - 15:00","tuesday":"08:00 - 15:00","wednesday":"08:00 - 15:00","thursday":"08:00 - 15:00","friday":"08:00 - 12:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Potsdam","location":"DE~14467~Potsdam~Am Kanal 2-3","address":"Am Kanal 2-3","monday":"08:00 - 15:00","tuesday":"08:00 - 12:00","wednesday":"08:00 - 15:00","thursday":"08:00 - 12:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Quickborn","location":"DE~25451~Quickborn~Schleswag-HeinGas-Platz 1","address":"Schleswag-HeinGas-Platz 1","monday":"08:00 - 16:30","tuesday":"08:00 - 16:30","wednesday":"08:00 - 16:30","thursday":"08:00 - 16:30","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Recklinghausen","location":"DE~45661~Recklinghausen~Bochumer Str. 2","address":"Bochumer Str. 2","monday":"Closed","tuesday":"Closed","wednesday":"08:00 - 16:30","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Regensburg","location":"DE~93049~Regensburg~Lilienthalstrasse 7","address":"Lilienthalstrasse 7","monday":"08:00 - 15:00","tuesday":"08:00 - 15:00","wednesday":"08:00 - 15:00","thursday":"08:00 - 15:00","friday":"08:00 - 12:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Saarbruecken","location":"DE~66121~Saarbruecken~Heinrich-Boecking-Str. 10-14","address":"Heinrich-Boecking-Str. 10-14","monday":"09:00 - 16:00","tuesday":"09:00 - 16:00","wednesday":"09:00 - 16:00","thursday":"09:00 - 16:00","friday":"09:00 - 16:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Saffig","location":"DE~56648~Saffig~Rauschermuhle","address":"Rauschermuhle","monday":"Closed","tuesday":"08:30 - 16:00","wednesday":"Closed","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Salzgitter","location":"DE~38226~Salzgitter~Joachim-Campe-Strasse 14","address":"Joachim-Campe-Strasse 14","monday":"09:00 - 17:00","tuesday":"09:00 - 17:00","wednesday":"09:00 - 17:00","thursday":"09:00 - 17:00","friday":"08:00 - 13:00","saturday":"Closed","sunday":"Closed"},
    {"city":"s-Hertogenbosch","location":"NL~5211 AK~s-Hertogenbosch~Willemsplein 4","address":"Willemsplein 4","monday":"08:00 - 17:00","tuesday":"08:00 - 17:00","wednesday":"08:00 - 17:00","thursday":"08:00 - 17:00","friday":"08:00 - 17:00","saturday":"Closed","sunday":"Closed"},
    {"city":"Siegen","location":"DE~57072~Siegen~Friedrichstr. 60","address":"Friedrichstr. 60","monday":"Closed","tuesday":"Closed","wednesday":"08:00 - 12:00","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Stade","location":"DE~21683~Stade~Bassenflether Chaussee","address":"Bassenflether Chaussee","monday":"09:00 - 15:00","tuesday":"Closed","wednesday":"Closed","thursday":"09:00 - 15:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Stadland","location":"DE~26935~Stadland~Dedesdorfer Strasse 2","address":"Dedesdorfer Strasse 2","monday":"09:15 - 15:00","tuesday":"09:15 - 15:00","wednesday":"09:15 - 15:00","thursday":"09:15 - 15:00","friday":"09:15 - 12:15","saturday":"Closed","sunday":"Closed"},
    {"city":"Trier","location":"DE~54294~Trier~Eurener Str. 33","address":"Eurener Str. 33","monday":"Closed","tuesday":"Closed","wednesday":"Closed","thursday":"10:00 - 14:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Wesel","location":"DE~46483~Wesel~Reeser Landstr. 41","address":"Reeser Landstr. 41","monday":"Closed","tuesday":"Closed","wednesday":"Closed","thursday":"08:00 - 12:00","friday":"Closed","saturday":"Closed","sunday":"Closed"},
    {"city":"Zwolle","location":"NL~8041 BL~Zwolle~Grote Voort 247","address":"Grote Voort 247","monday":"08:00 - 17:00","tuesday":"Closed","wednesday":"08:00 - 17:00","thursday":"Closed","friday":"Closed","saturday":"Closed","sunday":"Closed"},
]


def ensure_agent_columns(conn):
    cur = conn.cursor()
    for col, defn in [
        ("primary_kid",   "NVARCHAR(20)"),
        ("secondary_kid", "NVARCHAR(20)"),
        ("infosys_email", "NVARCHAR(200)"),
        ("eon_email",     "NVARCHAR(200)"),
        ("wic_location",  "NVARCHAR(500)"),
    ]:
        cur.execute(
            f"IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('agents') AND name='{col}') "
            f"ALTER TABLE agents ADD {col} {defn}")
    conn.commit()
    print("Agent columns: OK")


def ensure_wic_table(conn):
    cur = conn.cursor()
    cur.execute(
        "IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('wic_centers') AND name='open_time') "
        "DROP TABLE wic_centers")
    conn.commit()
    cur.execute("""
        IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name='wic_centers')
        CREATE TABLE wic_centers (
            id INT IDENTITY PRIMARY KEY,
            city NVARCHAR(200) NOT NULL,
            location NVARCHAR(500),
            address NVARCHAR(500),
            monday NVARCHAR(100), tuesday NVARCHAR(100), wednesday NVARCHAR(100),
            thursday NVARCHAR(100), friday NVARCHAR(100),
            saturday NVARCHAR(100), sunday NVARCHAR(100),
            active BIT DEFAULT 1,
            created_at DATETIME DEFAULT GETDATE()
        )
    """)
    conn.commit()
    print("wic_centers table: OK")


def seed_agents(conn):
    cur = conn.cursor()
    inserted = updated = 0
    for a in AGENTS:
        name  = a["name"]
        parts = name.rsplit(" ", 1)   # split on last space: "John Daniel Wendland" → ("John Daniel", "Wendland")
        first = parts[0]
        last  = parts[1] if len(parts) > 1 else ""
        pk    = _s(a["primary_kid"])
        sk    = _s(a["secondary_kid"])
        ie    = _s(a["infosys_email"])
        ee    = _s(a["eon_email"])
        wl    = _s(a["wic_location"])
        cur.execute("SELECT id FROM agents WHERE full_name=?", name)
        row = cur.fetchone()
        if row:
            cur.execute(
                "UPDATE agents SET primary_kid=?,secondary_kid=?,infosys_email=?,eon_email=?,wic_location=? "
                "WHERE id=?",
                pk, sk, ie, ee, wl, row[0])
            updated += 1
            print(f"  updated  {name}")
        else:
            cur.execute(
                "INSERT INTO agents (first_name,last_name,team_leader,primary_kid,secondary_kid,"
                "infosys_email,eon_email,wic_location,active) VALUES (?,?,?,?,?,?,?,?,1)",
                first, last, '', pk, sk, ie, ee, wl)
            inserted += 1
            print(f"  inserted {name}")
    conn.commit()
    print(f"Agents: inserted={inserted}, updated={updated}, total={len(AGENTS)}")


def seed_wic_centers(conn):
    cur = conn.cursor()
    inserted = updated = 0
    for w in WIC_CENTERS:
        city = w["city"]
        loc  = w.get("location", "")
        cur.execute(
            "SELECT id FROM wic_centers WHERE city=? AND COALESCE(location,'')=?",
            city, loc)
        row = cur.fetchone()
        if row:
            wic_id = row[0]
            cur.execute(
                "UPDATE wic_centers SET location=?,address=?,monday=?,tuesday=?,wednesday=?,"
                "thursday=?,friday=?,saturday=?,sunday=? WHERE id=?",
                loc, w.get("address",""),
                w.get("monday",""), w.get("tuesday",""), w.get("wednesday",""),
                w.get("thursday",""), w.get("friday",""),
                w.get("saturday",""), w.get("sunday",""), wic_id)
            updated += 1
            print(f"  updated  {city}")
        else:
            cur.execute(
                "INSERT INTO wic_centers (city,location,address,monday,tuesday,wednesday,"
                "thursday,friday,saturday,sunday,active) VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                city, loc, w.get("address",""),
                w.get("monday",""), w.get("tuesday",""), w.get("wednesday",""),
                w.get("thursday",""), w.get("friday",""),
                w.get("saturday",""), w.get("sunday",""))
            inserted += 1
            print(f"  inserted {city}")
    conn.commit()
    print(f"WIC Centers: inserted={inserted}, updated={updated}, total={len(WIC_CENTERS)}")


if __name__ == "__main__":
    print(f"Connecting to {DB_SERVER}/{DB_NAME}...")
    try:
        conn = get_conn()
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
    print("Connected.")
    ensure_agent_columns(conn)
    ensure_wic_table(conn)
    seed_agents(conn)
    seed_wic_centers(conn)
    conn.close()
    print("Done.")
